from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import check_config, load_config
from .server import RoomsServer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="roomsctl")
    parser.add_argument("command", choices=("check", "serve"))
    parser.add_argument("--config", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        problems = check_config(config, for_serve=args.command == "serve")
    except (OSError, ValueError, KeyError) as error:
        parser.error(f"invalid configuration: {error}")
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}", file=sys.stderr)
        return 1
    if args.command == "check":
        print("OK: configuration is valid")
    else:
        RoomsServer(config).serve()
    return 0
