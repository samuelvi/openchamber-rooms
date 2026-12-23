import json
import os
import pwd
import sys
import tomllib
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms import VERSION
from rooms.config import Config, check_config, load_config

ROOT = Path(__file__).resolve().parents[1]


class ExampleConfigTests(unittest.TestCase):
    def test_readme_links_each_guide_directly(self):
        readme = (ROOT / "README.md").read_text()
        for guide in [ROOT / "SECURITY.md", *(ROOT / "docs").glob("*.md")]:
            with self.subTest(guide=guide.name):
                self.assertIn(f"]({guide.relative_to(ROOT).as_posix()})", readme)

    def test_server_and_plugin_versions_match(self):
        manifest = json.loads((ROOT / "extension/package.json").read_text())
        lock = json.loads((ROOT / "extension/package-lock.json").read_text())
        project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
        for package in (manifest, lock, lock["packages"][""], project):
            self.assertEqual(package["version"], VERSION)
        self.assertIn(f" {VERSION} ", (ROOT / "README.md").read_text())

    def test_example_matches_the_extension_and_service(self):
        manifest = json.loads((ROOT / "extension/package.json").read_text())
        sockets = manifest["openchamber"]["contributes"]["service"]["permissions"]["sockets"]
        socket_path = next(item["path"] for item in sockets if item["id"] == "rooms")
        unit = (ROOT / "deploy/openchamber-rooms.service").read_text().splitlines()
        init = (ROOT / "deploy/openchamber-rooms.initd").read_text()
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root / "etc/openchamber-rooms/rooms.json"
            path.parent.mkdir(parents=True)
            path.write_bytes((ROOT / "config.example.json").read_bytes())
            config = load_config(path)
            self.assertEqual(config.socket_path, root / socket_path.lstrip("/"))
            self.assertEqual(config.database_path, root / "var/lib/openchamber-rooms/rooms.sqlite3")
            self.assertEqual(config.agents["main"].password_file, path.parent / "main.password")
            self.assertEqual(config.agents["main"].socket_path, root / "run/rooms-main/api.sock")
            self.assertEqual(config.session_directories, {"main": root / "srv/openchamber-rooms/main"})
            specs = config.session_directories["main"] / "specs"
            self.assertEqual(config.projects, {"main": specs})
            self.assertIn(f"ReadWritePaths=/{specs.relative_to(root)}", unit)
            self.assertIn(f"User={config.owner}", unit)
            self.assertEqual(config.member_groups, ("room-members",))
            self.assertIn(f"Group={config.member_groups[0]}", unit)
            self.assertIn(f'command_user="${{command_user:-{config.owner}:{config.member_groups[0]}}}"', init)
            self.assertIn(f'config="/{path.relative_to(root)}"', init)
            self.assertTrue(config.requests_enabled)
            self.assertEqual(config.expiration_days, 7)


class ConfigCheckTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("rooms.config.platform.system", return_value="Linux"))
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        password = root / "password"
        password.write_text("test-only")
        password.chmod(0o600)
        owner = pwd.getpwuid(os.geteuid()).pw_name
        self.config = Config(root / "socket", root / "db", "http://localhost", password, owner, (), {"main": root})

    def test_linux_is_required_for_peer_credentials(self):
        with patch("rooms.config.platform.system", return_value="Darwin"):
            self.assertIn("SO_PEERCRED", check_config(self.config)[0])

    def test_require_sqlite_returning_before_startup(self):
        with patch("rooms.config.sqlite3.sqlite_version_info", (3, 34, 1)):
            self.assertIn("SQLite 3.35.0", check_config(self.config)[0])
        with patch("rooms.config.sqlite3.sqlite_version_info", (3, 35, 0)):
            self.assertEqual(check_config(self.config), [])

    def test_project_ids_must_be_usable_in_requests(self):
        root = self.config.projects["main"]
        for project in ("", "  ", "bad\0id", "x" * 257):
            with self.subTest(project=project):
                config = replace(self.config, projects={project: root})
                self.assertTrue(any("project IDs" in problem for problem in check_config(config)))
        self.assertEqual(check_config(replace(self.config, projects={"x" * 256: root})), [])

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
    def test_explicit_and_legacy_directories(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            path = root / "rooms.json"
            path.write_text(json.dumps({
                "owner": "owner", "openchamber_port": 3000, "socket_path": "sock", "database_path": "db",
                "projects": {"a": {"directory": "A", "specs": "A/docs/specs"}, "b": "B/specs", "c": "C/docs"},
            }))
            config = load_config(path)
            self.assertEqual(config.session_directories, {"a": root / "A", "b": root / "B"})
            self.assertEqual(config.projects["a"], root / "A/docs/specs")
            config.session_directories["a"] = root / "B"
            self.assertIn("specs must be inside the session directory: a", check_config(config))

    def test_managed_opencode_uses_only_the_local_web_port(self):
        raw = {"socket_path": "sock", "database_path": "db", "owner": "owner", "openchamber_port": 3000}
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rooms.json"
            path.write_text(json.dumps(raw))
            config = load_config(path)
            self.assertEqual(config.opencode_url, "http://127.0.0.1:3000")
            self.assertIsNone(config.opencode_password_file)
            for other in ({"opencode_url": "https://example.com"}, {"opencode_password_file": "password"},
                          {"openchamber_port": 0}, {"openchamber_port": 65536}, {"openchamber_port": True},
                          {"openchamber_port": "3000@other"}):
                path.write_text(json.dumps(raw | other))
                with self.subTest(other=other), self.assertRaises(ValueError):
                    load_config(path)

    def test_password_file_is_required(self):
        raw = json.loads((ROOT / "config.example.json").read_text())
        del raw["projects"]["main"]["opencode_password_file"]
        with TemporaryDirectory() as folder:
            path = Path(folder) / "rooms.json"
            path.write_text(json.dumps(raw))
            with self.assertRaisesRegex(ValueError, "configuration paths"):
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
