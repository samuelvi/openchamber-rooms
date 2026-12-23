import argparse
import sys
from pathlib import Path

from .config import check_config, load_config
from .errors import RoomsError
from .identity import Identity, lookup
from .server import RoomsServer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="roomsctl")
    parser.add_argument("command", choices=("check", "serve", "transfer-owner"))
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--to", help="successor account for an offline transfer")
    args = parser.parse_args(argv)
    if (args.command == "transfer-owner") != bool(args.to):
        parser.error("transfer-owner requires --to; other commands do not accept it")
    try:
        config = load_config(args.config)
        problems = check_config(config, for_serve=args.command != "check")
        if args.to:
            successor = Identity(lookup(args.to).pw_uid, args.to)
            if not config.database_path.is_file():
                problems.append("transfer requires an existing database")
    except (OSError, ValueError, KeyError) as error:
        parser.error(f"invalid configuration: {error}")
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}", file=sys.stderr)
        return 1
    if args.command == "check":
        print("OK: configuration is valid")
    else:
        try:
            server = RoomsServer(config)
            if args.to:
                try:
                    server.store.transfer_owner(server.owner, successor)
                    print("Ownership transferred; update service identity, configuration and file ownership before start.")
                finally:
                    server.store.db.close()
                    server.store.process_lock.close()
            else:
                server.serve()
        except (KeyError, RoomsError) as error:
            print(f"ERROR: {error}", file=sys.stderr)
            return 1
    return 0
