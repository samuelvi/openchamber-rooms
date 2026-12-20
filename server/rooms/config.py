from __future__ import annotations

import json
import os
import platform
import pwd
from dataclasses import dataclass
from pathlib import Path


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
    raw = json.loads(path.read_text(encoding="utf-8"))
    projects = {
        str(key): Path(value).expanduser().resolve()
        for key, value in raw.get("projects", {}).items()
    }
    return Config(
        socket_path=Path(raw["socket_path"]).expanduser(),
        database_path=Path(raw["database_path"]).expanduser(),
        opencode_url=str(raw["opencode_url"]).rstrip("/"),
        opencode_password_file=(
            Path(raw["opencode_password_file"]).expanduser()
            if raw.get("opencode_password_file")
            else None
        ),
        owner=str(raw["owner"]),
        members=tuple(str(item) for item in raw.get("members", [])),
        projects=projects,
        specs_suffix=str(raw.get("specs_suffix", ".md")),
    )


def check_config(config: Config, for_serve: bool = False) -> list[str]:
    problems: list[str] = []
    if platform.system() != "Linux":
        problems.append("production requires Linux for SO_PEERCRED UID authentication")
    if not config.socket_path.is_absolute():
        problems.append("socket_path must be absolute")
    if not config.database_path.is_absolute():
        problems.append("database_path must be absolute")
    names = (config.owner,) + config.members
    for name in names:
        try:
            pwd.getpwnam(name)
        except KeyError:
            problems.append(f"configured system user does not exist: {name}")
    if not config.projects:
        problems.append("at least one project is required")
    for project, root in config.projects.items():
        if not root.is_dir():
            problems.append(f"project root does not exist: {project}")
    if config.opencode_password_file:
        if not config.opencode_password_file.is_file():
            problems.append("OpenCode password file does not exist")
        elif config.opencode_password_file.stat().st_mode & 0o077:
            problems.append("OpenCode password file must not be group/world readable")
    if for_serve and os.geteuid() != getattr(pwd.getpwnam(config.owner), "pw_uid", -1):
        problems.append(f"server must run as configured owner: {config.owner}")
    return problems
