from __future__ import annotations

import json
import os
import platform
import pwd
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Config:
    socket_path: Path
    database_path: Path
    opencode_url: str
    opencode_password_file: Path | None
    owner: str
    members: tuple[str, ...]
    projects: dict[str, Path]
    specs_suffix: str = ".md"


def load_config(path: Path) -> Config:
    path = path.resolve()
    raw = json.loads(path.read_text(encoding="utf-8"))

    def local(value: str) -> Path:
        if not isinstance(value, str) or not value.strip() or "\0" in value:
            raise ValueError("configuration paths must be non-empty strings")
        # Keep the last component intact: a socket symlink is not its target.
        target = path.parent / Path(value).expanduser()
        return target.parent.resolve() / target.name

    valid_structure = isinstance(raw, dict) and isinstance(raw.get("projects", {}), dict)
    if not valid_structure:
        raise ValueError("configuration and projects must be objects")
    members = raw.get("members", [])
    if not isinstance(members, list) or not all(isinstance(item, str) for item in members):
        raise ValueError("members must be a list of usernames")
    password = raw.get("opencode_password_file")
    return Config(
        socket_path=local(raw["socket_path"]),
        database_path=local(raw["database_path"]),
        opencode_url=str(raw["opencode_url"]).rstrip("/"),
        opencode_password_file=local(password) if password else None,
        owner=str(raw["owner"]),
        members=tuple(members),
        projects={key: local(value).resolve() for key, value in raw.get("projects", {}).items()},
        specs_suffix=str(raw.get("specs_suffix", ".md")),
    )


def check_config(config: Config, for_serve: bool = False) -> list[str]:
    problems: list[str] = []
    if platform.system() != "Linux":
        problems.append("production requires Linux for SO_PEERCRED UID authentication")
    endpoint = urlsplit(config.opencode_url)
    if (endpoint.scheme not in {"http", "https"} or not endpoint.hostname or
            endpoint.username is not None or endpoint.query or endpoint.fragment):
        problems.append("opencode_url must be an HTTP(S) base URL without credentials, query or fragment")
    if config.socket_path == config.database_path:
        problems.append("socket and database must use different paths")
    if config.socket_path.is_symlink() or (config.socket_path.exists() and not config.socket_path.is_socket()):
        problems.append("socket path is occupied by a non-socket or symbolic link")
    names = (config.owner,) + config.members
    for name in names:
        try:
            pwd.getpwnam(name)
        except KeyError:
            problems.append(f"configured system user does not exist: {name}")
    if not config.projects:
        problems.append("at least one project is required")
    if len(set(config.projects.values())) != len(config.projects):
        problems.append("project roots must be distinct for exclusive spec reservations")
    for project, root in config.projects.items():
        if not root.is_dir():
            problems.append(f"project root does not exist: {project}")
    if not config.opencode_password_file:
        problems.append("OpenCode password file is required")
    else:
        if not config.opencode_password_file.is_file():
            problems.append("OpenCode password file does not exist")
        elif config.opencode_password_file.stat().st_mode & 0o077:
            problems.append("OpenCode password file must not be group/world readable")
        elif not config.opencode_password_file.read_text(encoding="utf-8").strip():
            problems.append("OpenCode password file is empty")
    if for_serve:
        try:
            owner_uid = pwd.getpwnam(config.owner).pw_uid
        except KeyError:
            owner_uid = -1
        if os.geteuid() != owner_uid:
            problems.append(f"server must run as configured owner: {config.owner}")
    return problems
