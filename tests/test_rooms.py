import socket
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))

from rooms.config import Agent, Config
from rooms.errors import RoomsError
from rooms.identity import Identity, lookup
from rooms.server import RoomsServer


class FakeOpenCode:
    def __init__(self):
        self.by_id: dict[str, dict[str, object]] = {"ses_a": {"id": "ses_a", "title": "Synthetic"}}
        self.prompts = []

    def session(self, session_id):
        if session_id not in self.by_id:
            raise RoomsError("NOT_FOUND", "session not found")
        return self.by_id[session_id]

    def sessions(self, directory):
        # Include unrelated sessions so the Rooms filter is exercised independently.
        return self.by_id.values()

    def messages(self, session_id):
        self.session(session_id)
        return [{"type": "user", "text": "synthetic"}]

    def prompt(self, session_id, message_id, text):
        self.session(session_id)
        self.prompts.append((session_id, message_id, text))


def project_server(case, root, owner, members):
    project = root / "main"
    project.mkdir(mode=0o700)
    endpoint = root / "agent.sock"
    case.enterContext(socket.socket(socket.AF_UNIX)).bind(str(endpoint))
    endpoint.chmod(0o600)
    password = root / "agent.password"
    password.write_text("test-only")
    password.chmod(0o600)
    config = Config(
        socket_path=root / "rooms.sock", database_path=root / "rooms.sqlite3",
        opencode_url="", opencode_password_file=None, owner=owner, members=members,
        projects={"main": project}, session_directories={"main": project},
        agents={"main": Agent(endpoint, password)},
    )
    upstream = FakeOpenCode()
    upstream.by_id["ses_a"]["location"] = {"directory": str(project)}
    with patch("rooms.server.OpenCode", return_value=upstream):
        return RoomsServer(config), upstream


def synthetic_accounts(case, *names):
    accounts = {name: SimpleNamespace(pw_name=name, pw_uid=i, pw_gid=1000) for i, name in enumerate(names, 1100)}
    case.enterContext(patch("rooms.identity.lookup", side_effect=lambda n: accounts[n] if n in accounts else lookup(n)))
    return accounts


class RoomsTestCase(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.accounts = synthetic_accounts(self, "room1", "user1", "user2")
        self.server, self.upstream = project_server(self, root, "room1", ("user1", "user2"))
        (root / "main/one.md").write_text("# One\n", encoding="utf-8")

    def tearDown(self):
        self.server.store.db.close()
        self.server.store.process_lock.close()

    def call(self, actor, op, **input):
        peer = Identity(self.accounts[actor].pw_uid, actor)
        return self.server.dispatch(peer, {"v": 1, "requestId": "r", "op": op, "input": input})

    def share_room(self, *members: str) -> dict:
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        for username in members:
            room = self.call("room1", "rooms.invite", roomId=room["id"], username=username)
        return room


class RoomsTests(RoomsTestCase):
    def test_owner_shares_and_member_sees_only_shared_room(self):
        room = self.share_room("user1")
        member_room = self.call("user1", "rooms.get", roomId=room["id"])
        self.assertEqual(member_room, {**room, "role": "member"})
        self.assertEqual(self.call("user1", "rooms.list"), [member_room])
        self.assertEqual(self.call("user2", "rooms.list"), [])
        with self.assertRaises(RoomsError) as forbidden:
            self.call("user2", "rooms.get", roomId=room["id"])
        self.assertEqual(forbidden.exception.code, "FORBIDDEN")
        with self.assertRaises(RoomsError) as missing:
            self.call("user2", "rooms.get", roomId="absent")
        self.assertEqual(missing.exception.code, forbidden.exception.code)
        self.assertEqual(str(missing.exception), str(forbidden.exception))

    def test_send_is_idempotent(self):
        room = self.share_room("user1")
        args = {"roomId": room["id"], "nonce": "n"}
        first = self.call("user1", "chat.send", **args, text="hello")
        again = self.call("user1", "chat.send", **args, text="hello")
        self.assertEqual(first, again)
        self.assertEqual(first["state"], "accepted")
        self.assertEqual(first["message_id"], self.upstream.prompts[0][1])
        for actor, text, code in [("user1", "different", "INVALID"), ("room1", "hello", "FORBIDDEN")]:
            with self.subTest(actor=actor), self.assertRaises(RoomsError) as error:
                self.call(actor, "chat.send", **args, text=text)
            self.assertEqual(error.exception.code, code)
        self.assertEqual(len(self.upstream.prompts), 1)

    def test_message_limit_counts_utf8_bytes(self):
        room = self.share_room()
        text = "ñ" * 8192
        self.call("room1", "chat.send", roomId=room["id"], nonce="fits", text=text)
        with self.assertRaises(RoomsError) as error:
            self.call("room1", "chat.send", roomId=room["id"], nonce="large", text=text + "a")
        self.assertEqual(error.exception.code, "INVALID")
        self.assertEqual(len(self.upstream.prompts), 1)

    def test_submission_permissions_and_terminal_states(self):
        room = self.share_room("user1", "user2")
        store = self.server.store
        with store.lock, store.db:
            store._prepare_submission(room["id"], "user1", "n", "hello")
        with self.assertRaises(RoomsError) as error:
            self.call("user2", "chat.cancel", roomId=room["id"], nonce="n")
        self.assertEqual(error.exception.code, "FORBIDDEN")
        cancelled = self.call("room1", "chat.cancel", roomId=room["id"], nonce="n")
        self.assertEqual(cancelled["state"], "cancelled")
        self.assertEqual(self.call("user1", "chat.cancel", roomId=room["id"], nonce="n"), cancelled)
        with self.assertRaises(RoomsError) as error:
            store.transition(room["id"], "user1", "n", "dispatching")
        self.assertEqual(error.exception.code, "INVALID")

    def test_spec_limit_applies_to_reads_and_writes(self):
        room = self.share_room()
        args = {"roomId": room["id"], "projectId": "main", "path": "one.md"}
        path = self.server.config.projects["main"] / "one.md"
        text = "ñ" * (128 * 1024)
        lease = self.call("room1", "specs.acquire", **args)
        version = self.call("room1", "specs.read", **args)["version"]
        saved = self.call("room1", "specs.save", **args, **lease, text=text, baseVersion=version)
        self.assertEqual(saved["text"], text)
        with self.assertRaises(RoomsError) as write_error:
            self.call("room1", "specs.save", **args, **lease, text=text + "a", baseVersion=saved["version"])
        self.assertEqual(write_error.exception.code, "INVALID")
        self.assertEqual(path.read_bytes(), text.encode())
        path.write_bytes(text.encode() + b"a")
        with self.assertRaises(RoomsError) as read_error:
            self.call("room1", "specs.read", **args)
        self.assertEqual(read_error.exception.code, "INVALID")

    def test_stale_spec_is_rejected(self):
        room = self.share_room()
        args = {"roomId": room["id"], "projectId": "main", "path": "one.md"}
        lease = self.call("room1", "specs.acquire", **args)
        read = self.call("room1", "specs.read", **args)
        changes = {**args, "token": lease["token"], "generation": lease["generation"], "text": "# Changed\n"}
        with self.assertRaises(RoomsError) as error:
            self.call("room1", "specs.save", **changes, baseVersion="stale")
        self.assertEqual(error.exception.code, "STALE_VERSION")
        saved = self.call("room1", "specs.save", **changes, baseVersion=read["version"])
        self.assertEqual(saved["text"], "# Changed\n")

    def test_path_escape_and_non_member_are_rejected(self):
        room = self.share_room()
        with self.assertRaises(RoomsError):
            self.call("user1", "rooms.get", roomId=room["id"])
        with self.assertRaises(RoomsError):
            self.call("room1", "specs.read", projectId="main", path="../one.md", roomId=room["id"])


if __name__ == "__main__":
    unittest.main()
