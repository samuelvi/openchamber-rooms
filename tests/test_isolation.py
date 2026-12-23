import json
import socket
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.config import check_agents, load_config
from rooms.errors import RoomsError
from rooms.identity import Identity
from rooms.opencode import OpenCode
from rooms.server import RoomsServer
from rooms.storage import Store
from tests.test_rooms import FakeOpenCode, synthetic_accounts


class IsolationTests(unittest.TestCase):
    def setUp(self):
        self.accounts = synthetic_accounts(self, "owner", "user1", "user2")
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        projects = {}
        self.agents = {}
        for key in ("A", "B"):
            directory = root / key
            specs = directory / "specs"
            specs.mkdir(parents=True)
            (specs / "note.md").write_text(key)
            password = root / f"{key}.password"
            password.write_text(f"test-{key}")
            password.chmod(0o600)
            endpoint = root / f"{key}.sock"
            sock = self.enterContext(socket.socket(socket.AF_UNIX))
            sock.bind(str(endpoint))
            endpoint.chmod(0o600)
            projects[key] = {"directory": key, "specs": f"{key}/specs", "opencode_socket": endpoint.name,
                             "opencode_password_file": password.name}
            agent = FakeOpenCode()
            agent.by_id = {key: {"id": key, "location": {"directory": str(directory)}}}
            self.agents[key] = agent
        self.path = root / "rooms.json"
        self.path.write_text(json.dumps({"owner": "owner", "members": ["user1", "user2"], "projects": projects,
                                         "socket_path": "rooms.sock", "database_path": "rooms.db"}))
        self.config = load_config(self.path)

    def start(self):
        def connect(endpoint, password):
            self.assertEqual(password, f"test-{endpoint.stem}")
            return self.agents[endpoint.stem]

        with patch("rooms.server.OpenCode", side_effect=connect):
            self.server = RoomsServer(self.config)
        self.addCleanup(self.server.store.process_lock.close)
        self.addCleanup(self.server.store.db.close)
        self.rooms = {}
        for key, user in [("A", "user1"), ("B", "user2")]:
            room = self.call("owner", "rooms.share", projectId=key, sessionId=key)
            self.rooms[key] = room["id"]
            self.call("owner", "rooms.invite", roomId=room["id"], username=user)

    def call(self, actor, op, **data):
        peer = Identity(self.accounts[actor].pw_uid, actor)
        return self.server.dispatch(peer, {"v": 1, "requestId": "test", "op": op, "input": data})

    def test_only_the_rooms_agent_receives_prompts(self):
        self.start()
        for key, other, user in [("A", "B", "user1"), ("B", "A", "user2")]:
            own, foreign = self.rooms[key], self.rooms[other]
            self.assertEqual([r["id"] for r in self.call(user, "rooms.list")], [own])
            for op, args in [
                ("chat.history", {"roomId": foreign}),
                ("chat.send", {"roomId": foreign}),
                ("chat.send", {"roomId": own, "projectId": other}),
                ("chat.send", {"roomId": own, "sessionId": other}),
                ("specs.read", {"roomId": own, "projectId": other, "path": "note.md"}),
                ("specs.save", {"roomId": foreign, "projectId": other, "path": "note.md"}),
                ("forms.reply", {"roomId": foreign}),
            ]:
                with self.subTest(op=op, args=args), self.assertRaises(RoomsError) as error:
                    self.call(user, op, **args, text="forbidden", nonce="x")
                self.assertEqual(error.exception.code, "FORBIDDEN")
            self.call(user, "chat.send", roomId=own, text=key, nonce="ok")
        for key, user in [("A", "user1"), ("B", "user2")]:
            self.assertEqual([p[2] for p in self.agents[key].prompts], [f"[{user}] {key}"])

    def add_second_project(self):
        self.agents["B"].by_id["B2"] = {**self.agents["B"].by_id["B"], "id": "B2", "title": "Shared B"}
        room = self.call("owner", "rooms.get", roomId=self.rooms["A"])
        args = {"roomId": room["id"], "revision": room["revision"], "projectId": "B", "sessionId": "B2"}
        with self.assertRaises(RoomsError):
            self.call("user1", "rooms.addProject", **args)
        with self.assertRaises(RoomsError):
            self.call("owner", "rooms.addProject", **(args | {"sessionId": "B"}))
        return self.call("owner", "rooms.addProject", **args)

    def test_multiple_projects_route_prompts_and_leases_independently(self):
        self.start()
        room = self.add_second_project()
        self.assertEqual([p["projectId"] for p in room["projects"]], ["A", "B"])
        args = {"roomId": room["id"], "projectId": "B", "sessionId": "B2"}
        with self.assertRaises(RoomsError):
            self.call("user1", "chat.send", roomId=room["id"], text="ambiguous", nonce="1")
        self.call("user1", "chat.send", **args, text="second", nonce="2")
        self.assertEqual(self.agents["B"].prompts[0][0], "B2")
        self.assertFalse(self.agents["A"].prompts)
        history = self.call("user1", "chat.history", roomId=room["id"], projectId="A")
        self.assertEqual(history["submissions"], [])
        self.assertEqual(len(self.call("user1", "chat.history", **args)["submissions"]), 1)
        lease = self.call("user1", "specs.acquire", **args, path="note.md")
        self.call("owner", "rooms.removeProject", roomId=room["id"], projectId="B", revision=room["revision"])
        for op in ("specs.read", "specs.renew", "chat.history", "chat.send"):
            with self.assertRaises(RoomsError) as denied:
                self.call("user1", op, **args, path="note.md", **lease)
            self.assertEqual(denied.exception.code, "FORBIDDEN")
        self.assertTrue(self.call("user2", "specs.acquire", roomId=self.rooms["B"], projectId="B", path="note.md"))

    def test_native_files_follow_union_until_last_grant_is_removed(self):
        self.start()
        def projects():
            return [item["id"] for item in self.call("user1", "projects.list")]

        args = {"projectId": "B", "path": "specs/note.md"}
        self.assertEqual(projects(), ["A"])
        with self.assertRaises(RoomsError):
            self.call("user1", "files.read", **args)
        room = self.add_second_project()
        self.assertEqual(projects(), ["A", "B"])
        self.call("owner", "rooms.invite", roomId=self.rooms["B"], username="user1")
        self.call("owner", "rooms.revoke", roomId=self.rooms["B"], username="user1")
        self.assertEqual(self.call("user1", "files.read", **args), "B")
        self.call("owner", "rooms.removeProject", roomId=room["id"], projectId="A", revision=room["revision"])
        self.assertEqual(projects(), ["B"])
        self.assertEqual(self.call("user1", "rooms.get", roomId=room["id"])["sessionId"], "B2")
        self.call("owner", "rooms.close", roomId=room["id"])
        self.assertEqual(projects(), [])
        for op in ("files.read", "files.list", "files.stat"):
            with self.assertRaises(RoomsError) as denied:
                self.call("user1", op, **args)
            self.assertEqual(denied.exception.code, "FORBIDDEN")
        self.call("owner", "rooms.reopen", roomId=room["id"])
        self.assertEqual(projects(), [])

    def test_native_paths_cannot_follow_links_or_cross_projects(self):
        self.start()
        a, b = self.config.session_directories.values()
        (a / "alias").symlink_to(b)
        (a / "copy").hardlink_to(b / "specs/note.md")
        (a / ".secret").write_text("private")
        self.assertEqual([e["name"] for e in self.call("user1", "files.list", projectId="A")], ["specs"])
        for path in ["../B/specs/note.md", "/etc/passwd", "alias/specs/note.md", "copy", ".secret"]:
            with self.subTest(path=path), self.assertRaises(RoomsError):
                self.call("user1", "files.read", projectId="A", path=path)

    def test_reconnect_checks_socket_and_parent_permissions_before_connecting(self):
        endpoint = self.config.agents["A"].socket_path
        client = OpenCode(endpoint, "test-A")
        for path, mode in [(endpoint, 0o660), (endpoint.parent, 0o720)]:
            with self.subTest(path=path), patch("rooms.opencode.socket.socket") as connect:
                previous = path.stat().st_mode & 0o777
                try:
                    path.chmod(mode)
                    with self.assertRaises(RoomsError) as error:
                        client.session("A")
                    self.assertEqual(error.exception.code, "OFFLINE")
                    connect.assert_not_called()
                finally:
                    path.chmod(previous)

    def test_session_move_and_outage_fail_closed(self):
        self.start()
        room = self.rooms["A"]
        self.agents["A"].by_id["A"]["location"] = {"directory": str(self.config.session_directories["B"])}
        with self.assertRaisesRegex(RoomsError, "outside"):
            self.call("user1", "chat.send", roomId=room, nonce="move", text="test")
        # A bound socket with no listener exercises the real adapter's failure path.
        self.server.agents["A"] = OpenCode(self.config.agents["A"].socket_path, "test-A")
        with self.assertRaises(RoomsError) as error:
            self.call("user1", "chat.send", roomId=room, nonce="offline", text="test")
        self.assertEqual(error.exception.code, "OFFLINE")
        self.call("user2", "chat.send", roomId=self.rooms["B"], nonce="b", text="online")
        self.assertEqual(len(self.agents["B"].prompts), 1)
        self.assertFalse(self.agents["A"].prompts)

    def test_specs_and_native_files_hide_the_same_entries(self):
        self.start()
        args = {"roomId": self.rooms["A"], "projectId": "A"}
        for name in (".draft.md", "bad\nname.md", "bad\\name.md"):
            (self.config.projects["A"] / name).write_text("private")
            for op in ("specs.read", "specs.acquire", "files.read"):
                path = "specs/" + name if op == "files.read" else name
                with self.subTest(op=op, path=path), self.assertRaises(RoomsError):
                    self.call("user1", op, path=path, **args)
        for op, path in [("specs.list", ""), ("files.list", "specs")]:
            items = self.call("user1", op, path=path, **args)
            self.assertEqual([item["name"] for item in items], ["note.md"])

    def test_disallow_linked_specs_and_replaced_root(self):
        self.start()
        a, b = self.config.projects.values()
        (a / "linked.md").hardlink_to(b / "note.md")
        args = {"roomId": self.rooms["A"], "projectId": "A"}
        self.assertEqual([x["name"] for x in self.call("user1", "specs.list", **args)], ["note.md"])
        with self.assertRaises(RoomsError):
            self.call("user1", "specs.read", path="linked.md", **args)
        a.rename(a.with_name("old"))
        a.symlink_to(b)
        with self.assertRaises(RoomsError):
            self.call("user1", "specs.read", path="note.md", **args)
        self.assertTrue(check_agents(load_config(self.path)))

    def test_no_shared_endpoint_or_overlapping_project_roots(self):
        self.assertEqual(check_agents(self.config), [])
        a, b = self.config.agents.values()
        for agent in (replace(b, socket_path=a.socket_path), replace(b, password_file=a.password_file)):
            self.assertTrue(check_agents(replace(self.config, agents={"A": a, "B": agent})))
        nested = replace(self.config, session_directories={"A": self.path.parent, "B": self.path.parent / "B"})
        self.assertTrue(any("disjoint" in error for error in check_agents(nested)))
        with self.assertRaisesRegex(RoomsError, "dedicated"):
            RoomsServer(replace(self.config, agents={}))
        raw = json.loads(self.path.read_text())
        raw["projects"]["B"] = "B/specs"
        self.path.write_text(json.dumps(raw))
        with self.assertRaisesRegex(ValueError, "dedicated"):
            load_config(self.path)

    def test_owner_only_proxy_cannot_be_used_to_invite_members(self):
        config = replace(self.config, members=(), agents={}, opencode_url="http://127.0.0.1:3101")
        with patch("rooms.server.OpenCode", return_value=self.agents["A"]) as connect:
            self.server = RoomsServer(config)
        self.addCleanup(self.server.store.process_lock.close)
        self.addCleanup(self.server.store.db.close)
        connect.assert_called_once_with(config.opencode_url, None)
        room = self.call("owner", "rooms.share", projectId="A", sessionId="A")
        self.assertEqual(self.call("owner", "rooms.list"), [room])
        with self.assertRaises(RoomsError) as error:
            self.call("owner", "rooms.invite", roomId=room["id"], username="user1")
        self.assertEqual(error.exception.code, "FORBIDDEN")
        with self.assertRaises(RoomsError):
            self.call("user1", "projects.list")

    def test_cannot_reuse_invitations_on_different_agent_or_unbound_database(self):
        self.start()
        self.server.store.db.close()
        self.server.store.process_lock.close()
        a, b = self.config.agents.values()
        with self.assertRaisesRegex(RoomsError, "binding"):
            RoomsServer(replace(self.config, agents={"A": b, "B": a}))
        legacy = self.path.with_name("legacy.db")
        store = Store(legacy, self.server.owner)
        store.create_room("A", "A", "owner", "old", "old")
        store.db.close()
        store.process_lock.close()
        with self.assertRaisesRegex(RoomsError, "binding"):
            RoomsServer(replace(self.config, database_path=legacy))
