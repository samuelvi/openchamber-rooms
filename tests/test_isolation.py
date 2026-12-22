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
from rooms.opencode import OpenCode
from rooms.server import RoomsServer
from rooms.storage import Store
from tests.test_rooms import FakeOpenCode


class IsolationTests(unittest.TestCase):
    def setUp(self):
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
        return self.server.dispatch(actor, {"v": 1, "requestId": "test", "op": op, "input": data})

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

    def test_cannot_reuse_invitations_on_different_agent_or_unbound_database(self):
        self.start()
        self.server.store.db.close()
        self.server.store.process_lock.close()
        a, b = self.config.agents.values()
        with self.assertRaisesRegex(RoomsError, "binding"):
            RoomsServer(replace(self.config, agents={"A": b, "B": a}))
        legacy = self.path.with_name("legacy.db")
        store = Store(legacy)
        store.create_room("A", "A", "owner", "old", "old")
        store.db.close()
        store.process_lock.close()
        with self.assertRaisesRegex(RoomsError, "binding"):
            RoomsServer(replace(self.config, database_path=legacy))
