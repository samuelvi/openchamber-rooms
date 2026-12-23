import grp
import json
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from deploy.install_plugin import Web
from deploy.stage_server import OPENRC, ROOT, SERVICE, stage


class InstallationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "rooms.json"
        self.target = self.root / "new"
        self.raw = {"owner": "alternative.lead", "member_groups": ["development"], "members": [],
                    "socket_path": "/run/openchamber-rooms/rooms.sock",
                    "database_path": "/var/lib/openchamber-rooms/rooms.sqlite3",
                    "projects": {"main": {"opencode_socket": "/run/main/api.sock",
                                          "opencode_password_file": "main.password",
                                          "directory": "/srv/example", "specs": "/srv/example/docs"}}}
        self.path.write_text(json.dumps(self.raw))
        self.group = grp.getgrgid(0).gr_name

    def test_staged_service_uses_site_accounts_and_does_not_replace_files(self):
        stage(self.path, self.group, self.target)
        unit = (self.target / SERVICE).read_text()
        self.assertIn("User=alternative.lead\n", unit)
        self.assertIn(f"Group={self.group}\n", unit)
        self.assertIn("ReadWritePaths=/srv/example/docs\n", unit)
        self.assertIn(f"ExecStart={self.target}/roomsctl serve --config {self.path}", unit)
        init = self.target / OPENRC
        self.assertIn(f'command_user="alternative.lead:{self.group}"', init.read_text())
        subprocess.run(["sh", "-n", str(init)], check=True)
        subprocess.run([sys.executable, self.target / "roomsctl", "--help"], check=True, stdout=subprocess.DEVNULL)
        with self.assertRaises(FileExistsError):
            stage(self.path, self.group, self.target)
        self.assertEqual(unit, (self.target / SERVICE).read_text())

    def test_reject_ambiguous_template_values_before_writing(self):
        for owner in ("name\nUser=root", "name%u", "name:group", "$(id)"):
            self.path.write_text(json.dumps(self.raw | {"owner": owner}))
            with self.assertRaises(ValueError):
                stage(self.path, self.group, self.target)
            self.assertFalse(self.target.exists())

    def test_plugin_needs_explicit_replacement_and_matching_package(self):
        web = Web(3100)
        package = self.root / "rooms-web.zip"
        with zipfile.ZipFile(package, "w") as archive:
            archive.write(ROOT / "extension/package.json", "package.json")
        with patch.object(web, "request", return_value={"guests": [{"id": "rooms"}]}) as request:
            with self.assertRaisesRegex(ValueError, "already installed"):
                web.install(package, replace=False)
            request.assert_called_once_with("GET", "/api/guests")
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("package.json", '{"name":"different"}')
        with patch.object(web, "request") as request:
            with self.assertRaisesRegex(ValueError, "matching"):
                web.install(package, replace=True)
            request.assert_not_called()
