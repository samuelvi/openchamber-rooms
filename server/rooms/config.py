import json
import os
import platform
import pwd
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .limits import MAX_FIELD_CHARS, valid_field

DEFAULT_SPEC_SUFFIX = ".md"


def is_loopback_proxy(url: str) -> bool:
    try:
        port = urlsplit(url).port
    except ValueError:
        return False
    return bool(port) and url == f"http://127.0.0.1:{port}"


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
    members = raw.get("members", [])
    if not isinstance(members, list) or not all(isinstance(item, str) for item in members):
        raise ValueError("members must be a list of usernames")
    if "openchamber_port" in raw:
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
    for key, entry in projects.items():
        if isinstance(entry, dict):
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
        owner=str(raw["owner"]),
        members=tuple(members),
        projects=roots,
        session_directories=directories,
        specs_suffix=str(raw.get("specs_suffix", DEFAULT_SPEC_SUFFIX)),
    )


def check_config(config: Config, for_serve: bool = False) -> list[str]:
    problems: list[str] = []
    if platform.system() != "Linux":
        problems.append("production requires Linux for SO_PEERCRED UID authentication")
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
    if not valid_endpoint:
        problems.append("opencode_url must be a valid HTTP(S) base URL without credentials, query or fragment")
    if config.socket_path == config.database_path:
        problems.append("socket and database must use different paths")
    if config.socket_path.is_symlink() or (config.socket_path.exists() and not config.socket_path.is_socket()):
        problems.append("socket path is occupied by a non-socket or symbolic link")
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
    if for_serve and os.geteuid() != owner_uid:
        problems.append(f"server must run as configured owner: {config.owner}")
    return problems
