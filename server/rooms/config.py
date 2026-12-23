import grp
import json
import os
import platform
import pwd
import sqlite3
import stat
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .limits import MAX_FIELD_CHARS, valid_field

DEFAULT_SPEC_SUFFIX = ".md"
DEFAULT_EXPIRATION_DAYS = 7


def is_loopback_proxy(url: str) -> bool:
    try:
        port = urlsplit(url).port
    except ValueError:
        return False
    return bool(port) and url == f"http://127.0.0.1:{port}"


@dataclass(frozen=True)
class Agent:
    socket_path: Path
    password_file: Path


@dataclass(frozen=True)
class Config:
    socket_path: Path
    database_path: Path
    opencode_url: str
    opencode_password_file: Path | None
    owner: str
    members: tuple[str, ...]
    projects: dict[str, Path]
    specs_suffix: str = DEFAULT_SPEC_SUFFIX
    session_directories: dict[str, Path] = field(default_factory=dict)
    agents: dict[str, Agent] = field(default_factory=dict)
    labels: dict[str, str] = field(default_factory=dict)
    member_groups: tuple[str, ...] = ()
    requests_enabled: bool = False
    expiration_days: int = DEFAULT_EXPIRATION_DAYS


def _names(raw: dict, key: str) -> tuple[str, ...]:
    values = raw.get(key, [])
    if not isinstance(values, list) or not all(isinstance(v, str) and valid_field(v) for v in values):
        raise ValueError(f"{key} must be a list of non-empty names")
    return tuple(dict.fromkeys(values))


def load_config(path: Path) -> Config:
    path = path.resolve()
    raw = json.loads(path.read_text(encoding="utf-8"))

    def local(value: object) -> Path:
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise ValueError("configuration paths must be non-empty strings")
        # Keep the last component intact: a socket symlink is not its target.
        target = path.parent / Path(value).expanduser()
        return target.parent.resolve() / target.name

    valid_structure = isinstance(raw, dict) and isinstance(projects := raw.get("projects", {}), dict)
    if not valid_structure:
        raise ValueError("configuration and projects must be objects")
    if not isinstance(raw.get("owner"), str) or not valid_field(raw["owner"]):
        raise ValueError("owner must be a username")
    requests = raw.get("access_requests", {})
    if not isinstance(requests, dict) or requests.keys() - {"enabled", "expiration_days"}:
        raise ValueError("access_requests accepts enabled and expiration_days")
    enabled = requests.get("enabled", False)
    days = requests.get("expiration_days", DEFAULT_EXPIRATION_DAYS)
    if type(enabled) is not bool or type(days) is not int or not 1 <= days <= 365:
        raise ValueError("enabled must be boolean and expiration_days an integer from 1 to 365")
    agents = {}
    for key, entry in projects.items():
        if not isinstance(entry, dict) or not ({"opencode_socket", "opencode_password_file"} & entry.keys()):
            continue
        agents[key] = Agent(local(entry.get("opencode_socket")), local(entry.get("opencode_password_file")))
    if agents:
        if agents.keys() != projects.keys() or {"opencode_url", "opencode_password_file", "openchamber_port"} & raw.keys():
            raise ValueError("configure a dedicated OpenCode for every project without a shared endpoint")
        url = ""
        password_file = None
    elif "openchamber_port" in raw:
        if "opencode_url" in raw or "opencode_password_file" in raw:
            raise ValueError("choose either the OpenChamber proxy or direct OpenCode access")
        port = raw["openchamber_port"]
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("openchamber_port must be an integer from 1 to 65535")
        url = f"http://127.0.0.1:{port}"
        password_file = None
    else:
        url = str(raw["opencode_url"]).rstrip("/")
        password_file = local(raw["opencode_password_file"])
    roots = {}
    directories = {}
    labels = {}
    for key, entry in projects.items():
        if isinstance(entry, dict):
            label = entry.get("label", key)
            if not isinstance(label, str) or not valid_field(label):
                raise ValueError("invalid project label")
            labels[key] = label
            directories[key] = local(entry.get("directory")).resolve()
            roots[key] = local(entry.get("specs")).resolve()
        else:
            roots[key] = local(entry).resolve()
            if roots[key].name == "specs" and roots[key].parent != Path("/"):
                directories[key] = roots[key].parent
    return Config(
        socket_path=local(raw["socket_path"]),
        database_path=local(raw["database_path"]),
        opencode_url=url,
        opencode_password_file=password_file,
        owner=raw["owner"],
        members=_names(raw, "members"),
        member_groups=_names(raw, "member_groups"),
        requests_enabled=enabled,
        expiration_days=days,
        projects=roots,
        session_directories=directories,
        agents=agents,
        labels=labels,
        specs_suffix=str(raw.get("specs_suffix", DEFAULT_SPEC_SUFFIX)),
    )


def private_socket(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
        parent = path.parent.lstat()
    except OSError:
        return None
    if not stat.S_ISSOCK(info.st_mode) or info.st_mode & 0o077:
        return None
    if not stat.S_ISDIR(parent.st_mode) or parent.st_mode & 0o022:
        return None
    return info


def check_agents(config: Config) -> list[str]:
    if not config.agents:
        if config.members or config.member_groups or config.requests_enabled:
            return ["collaboration requires a dedicated OpenCode per project"]
        return []
    if config.agents.keys() != config.projects.keys() or config.agents.keys() != config.session_directories.keys():
        return ["each project requires an agent and an exact directory"]
    problems = []
    sockets: set[tuple[int, int]] = set()
    passwords: set[str] = set()
    roots: list[Path] = []
    for project, agent in config.agents.items():
        directory = config.session_directories[project]
        if directory == Path("/") or any(directory.is_relative_to(r) or r.is_relative_to(directory) for r in roots):
            problems.append(f"{project}: project directories must be disjoint")
        roots.append(directory)
        if not config.projects[project].resolve().is_relative_to(directory):
            problems.append(f"{project}: specs must be inside the project directory")
        endpoint = agent.socket_path
        info = private_socket(endpoint)
        if endpoint == config.socket_path or info is None:
            problems.append(f"{project}: provide a private OpenCode socket in a protected directory")
        else:
            identity = (info.st_dev, info.st_ino)
            if identity in sockets:
                problems.append("each project requires a distinct OpenCode socket")
            sockets.add(identity)
        path = agent.password_file
        if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
            problems.append(f"{project}: provide a private OpenCode password file")
            continue
        password = path.read_text(encoding="utf-8").strip()
        if not password or password in passwords:
            problems.append("each project requires a distinct non-empty OpenCode password")
        passwords.add(password)
    private = [config.database_path, config.socket_path]
    for agent in config.agents.values():
        private.extend((agent.password_file, agent.socket_path))
    if any(path.resolve().is_relative_to(root) for path in private for root in roots):
        problems.append("keep credentials, database and socket outside project directories")
    return problems


def check_config(config: Config, for_serve: bool = False) -> list[str]:
    problems: list[str] = []
    if platform.system() != "Linux":
        problems.append("production requires Linux for SO_PEERCRED UID authentication")
    if sqlite3.sqlite_version_info < (3, 35, 0):
        problems.append("Python must use SQLite 3.35.0 or later for access request updates")
    try:
        endpoint = urlsplit(config.opencode_url)
        # urlsplit validates the port only when it is accessed.
        valid_endpoint = (
            endpoint.scheme in {"http", "https"} and endpoint.hostname and endpoint.port != 0
            and endpoint.username is None and not endpoint.query and not endpoint.fragment
            and not any(char.isspace() for char in config.opencode_url)
        )
    except ValueError:
        valid_endpoint = False
    if not config.agents and not valid_endpoint:
        problems.append("opencode_url must be a valid HTTP(S) base URL without credentials, query or fragment")
    if config.socket_path == config.database_path:
        problems.append("socket and database must use different paths")
    if config.socket_path.is_symlink() or (config.socket_path.exists() and not config.socket_path.is_socket()):
        problems.append("socket path is occupied by a non-socket or symbolic link")
    for group in config.member_groups:
        try:
            grp.getgrnam(group)
        except KeyError:
            problems.append(f"configured system group does not exist: {group}")
    owner_uid = None
    for name in (config.owner, *config.members):
        try:
            account = pwd.getpwnam(name)
            if name == config.owner:
                owner_uid = account.pw_uid
        except KeyError:
            problems.append(f"configured system user does not exist: {name}")
    if not config.projects:
        problems.append("at least one project is required")
    if len(set(config.projects.values())) != len(config.projects):
        problems.append("project roots must be distinct for exclusive spec reservations")
    for project, root in config.projects.items():
        if not valid_field(project):
            problems.append(f"project IDs must be non-blank, at most {MAX_FIELD_CHARS} characters and free of NULs")
        directory = config.session_directories.get(project)
        if directory and (not directory.is_dir() or not root.is_relative_to(directory)):
            problems.append(f"specs must be inside the session directory: {project}")
        if not root.is_dir():
            problems.append(f"project root does not exist: {project}")
    problems.extend(check_agents(config))
    if not config.agents:
        problems.extend(_check_shared_connection(config))
    if for_serve and os.geteuid() != owner_uid:
        problems.append(f"server must run as configured owner: {config.owner}")
    return problems


def _check_shared_connection(config: Config) -> list[str]:
    problems = []
    password = config.opencode_password_file
    if password is None:
        if not is_loopback_proxy(config.opencode_url):
            problems.append("the OpenChamber proxy requires a local port")
    elif not password.is_file():
        problems.append("OpenCode password file does not exist")
    elif password.stat().st_mode & 0o077:
        problems.append("OpenCode password file must not be group/world readable")
    elif not password.read_text(encoding="utf-8").strip():
        problems.append("OpenCode password file is empty")
    return problems
