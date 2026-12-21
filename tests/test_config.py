import json
import os
import pwd
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.config import Config, check_config, load_config


class ConfigCheckTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        password = root / "password"
        password.write_text("test-only")
        password.chmod(0o600)
        owner = pwd.getpwuid(os.geteuid()).pw_name
        self.config = Config(root / "socket", root / "db", "http://localhost", password, owner, (), {"main": root})

    def test_only_the_owner_can_serve(self):
        self.assertEqual(check_config(self.config, for_serve=True), [])
        with patch("rooms.config.os.geteuid", return_value=os.geteuid() + 1):
            self.assertEqual(check_config(self.config), [])
            self.assertEqual(check_config(self.config, for_serve=True),
                             [f"server must run as configured owner: {self.config.owner}"])

    def test_opencode_endpoint(self):
        for url in ("http://localhost:4096", "https://[::1]:65535", "https://localhost"):
            with self.subTest(url=url):
                self.assertEqual(check_config(replace(self.config, opencode_url=url)), [])
        for url in ("http://localhost:abc", "http://localhost:65536", "http://localhost:0",
                    "http://bad host", "http://[::1"):
            with self.subTest(url=url):
                errors = check_config(replace(self.config, opencode_url=url))
                self.assertTrue(any("opencode_url" in error for error in errors))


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
                self.assertEqual(config.specs_suffix, ".md")
                self.assertEqual(config.socket_path, base / "run/server.sock")
                self.assertEqual(config.database_path, base / "state/rooms.db")
                self.assertEqual(config.opencode_password_file, base / "config/password")
                self.assertEqual(config.projects["main"], base / "code/specs")
                self.assertEqual(config.projects["fixed"], Path("/srv/fixed"))
