import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.config import check_agents, check_config, load_config
from rooms.identity import candidates, member_uid


class DirectoryTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "rooms.json"
        self.raw = {"owner": "lead", "member_groups": ["engineering", "support"], "members": ["guest"],
                    "openchamber_port": 3000, "socket_path": "sock", "database_path": "db",
                    "access_requests": {"enabled": True, "expiration_days": 3}}
        self.path.write_text(json.dumps(self.raw))
        self.config = load_config(self.path)

    def test_group_primary_supplementary_and_individual(self):
        accounts = {name: SimpleNamespace(pw_name=name, pw_uid=uid, pw_gid=gid) for name, uid, gid in [
            ("lead", 1200, 20), ("primary", 1201, 20), ("secondary", 1202, 10),
            ("service", 33, 20), ("other", 1203, 10), ("guest", 1204, 10)]}
        groups = {"engineering": SimpleNamespace(gr_gid=20), "support": SimpleNamespace(gr_gid=30)}
        self.enterContext(patch("rooms.identity.lookup", side_effect=accounts.__getitem__))
        self.enterContext(patch("rooms.identity.pwd.getpwall", return_value=list(accounts.values())))
        self.enterContext(patch("rooms.identity.grp.getgrnam", side_effect=groups.__getitem__))
        self.enterContext(patch("rooms.identity.os.getgrouplist", side_effect=lambda n, gid:
                                [gid, 30] if n == "secondary" else [gid]))
        self.assertEqual(candidates(self.config), {"primary", "secondary", "guest"})
        del groups["engineering"]
        self.assertEqual(candidates(self.config), {"secondary", "guest"})
        self.assertIsNone(member_uid(self.config, "missing"))
        self.assertEqual(self.config.expiration_days, 3)

    def test_collaboration_never_enables_personal_agent(self):
        config = replace(self.config, members=(), requests_enabled=False)
        self.assertTrue(check_agents(config))
        self.assertTrue(check_agents(replace(config, member_groups=(), requests_enabled=True)))
        with patch("rooms.config.grp.getgrnam", side_effect=KeyError):
            self.assertTrue(any("group" in p for p in check_config(config)))

    def test_invalid_access_settings(self):
        cases: list[dict] = [{"member_groups": "staff"}, {"members": [""]}, {"owner": None}]
        cases.extend({"access_requests": v} for v in [True, {"enabled": 1}, {"expiration_days": 0},
                                                       {"expiration_days": True}, {"expire": 3}])
        for values in cases:
            self.path.write_text(json.dumps(self.raw | values))
            with self.subTest(values=values), self.assertRaises(ValueError):
                load_config(self.path)
