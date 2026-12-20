from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rooms.config import check_config, load_config
from rooms.server import RoomsServer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="roomsctl")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check")
    check.add_argument("--config", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    config = load_config(Path(args.config))
    if args.command == "check":
        problems = check_config(config)
        if problems:
            for problem in problems:
                print(f"ERROR: {problem}", file=sys.stderr)
            return 1
        print("OK: configuration is valid")
        return 0
    problems = check_config(config, for_serve=True)
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}", file=sys.stderr)
        return 1
    RoomsServer(config).serve()
    return 0
