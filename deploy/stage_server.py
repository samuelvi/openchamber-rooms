"""Stage a fresh versioned server and matching service files without switching running services."""

import argparse
import grp
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "server"))
from rooms.config import Config, load_config

DEPLOY = ROOT / "deploy"
SERVICE = "openchamber-rooms.service"
OPENRC = "openchamber-rooms.initd"


def render(template: str, replacements: dict[str, str]) -> str:
    text = (DEPLOY / template).read_text()
    for prefix, line in replacements.items():
        text, count = re.subn("^" + re.escape(prefix) + ".*$", line, text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"unexpected {template} layout: {prefix}")
    return text


def service_files(config: Config, path: Path, group: str, target: Path) -> tuple[str, str]:
    # These are interpolated into both shell and systemd syntax. Refuse ambiguous names.
    for name in (config.owner, group):
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9._-]*", name):
            raise ValueError("use a simple Unix owner and socket group")
    for directory in (target, path, *config.projects.values()):
        if not re.fullmatch(r"/[a-zA-Z0-9_./-]+", str(directory)):
            raise ValueError("service template paths must be absolute with letters, digits, dot, slash, dash or underscore")
    if (config.socket_path != Path("/run/openchamber-rooms").resolve() / "rooms.sock"
            or config.database_path.parent != Path("/var/lib/openchamber-rooms").resolve()):
        raise ValueError("custom runtime or state directories require manually adapted service files")
    unit = render(SERVICE, {
        "User=": f"User={config.owner}", "Group=": f"Group={group}",
        "ExecStart=": f"ExecStart={target}/roomsctl serve --config {path}",
        "ReadWritePaths=/srv/": "\n".join(f"ReadWritePaths={root}" for root in config.projects.values()),
    })
    init = render(OPENRC, {
        "command=": f'command="{target}/roomsctl"', "config=": f'config="{path}"',
        "command_user=": f'command_user="{config.owner}:{group}"',
    })
    return unit, init


def stage(config_path: Path, group: str, destination: Path) -> None:
    config = load_config(config_path)
    unit, init = service_files(config, config_path, group, destination)
    grp.getgrnam(group)
    if not config.projects or destination.is_relative_to(ROOT):
        raise ValueError("configure projects and choose a new directory outside the package")
    destination.mkdir(mode=0o755)
    shutil.copy2(ROOT / "roomsctl", destination / "roomsctl")
    shutil.copytree(ROOT / "server", destination / "server", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (destination / SERVICE).write_text(unit)
    (destination / OPENRC).write_text(init)
    (destination / OPENRC).chmod(0o755)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--socket-group", required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        stage(args.config.resolve(), args.socket_group, args.destination.resolve())
    except (OSError, KeyError, ValueError) as error:
        parser.error(str(error))
    print("Server staged. Run roomsctl check as the owner and review the service file before activation.")


if __name__ == "__main__":
    main()
