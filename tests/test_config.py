import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.config import load_config


class ConfigTests(unittest.TestCase):
    def test_password_file_is_required(self):
        raw = json.loads((Path(__file__).parents[1] / "config.example.json").read_text())
        del raw["opencode_password_file"]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rooms.json"
            path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(KeyError, "opencode_password_file"):
                load_config(path)

    def test_move_configuration_between_user_roots(self):
        with TemporaryDirectory() as folder:
            for home in ("Users/user1", "home/user2"):
                base = Path(folder).resolve() / home
                path = base / "config/rooms.json"
                path.parent.mkdir(parents=True)
                path.write_text(json.dumps({
                    "socket_path": "../run/server.sock",
                    "database_path": "../state/rooms.db",
                    "opencode_password_file": "password",
                    "projects": {"main": "../code/specs", "fixed": "/srv/fixed"},
                    "owner": "room1", "opencode_url": "http://localhost:4096",
                }))
                config = load_config(path)
                self.assertEqual(config.socket_path, base / "run/server.sock")
                self.assertEqual(config.database_path, base / "state/rooms.db")
                self.assertEqual(config.opencode_password_file, base / "config/password")
                self.assertEqual(config.projects["main"], base / "code/specs")
                self.assertEqual(config.projects["fixed"], Path("/srv/fixed"))
