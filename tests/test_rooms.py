from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))

from rooms.config import Config
from rooms.errors import RoomsError
from rooms.server import RoomsServer


class FakeOpenCode:
    def __init__(self):
        self.sessions: dict[str, dict[str, object]] = {"ses_a": {"id": "ses_a", "title": "Synthetic"}}
        self.prompts = []

    def session(self, session_id):
        if session_id not in self.sessions:
            raise RoomsError("NOT_FOUND", "session not found")
        return self.sessions[session_id]

    def messages(self, session_id):
        self.session(session_id)
        return [{"role": "user", "text": "synthetic"}]

    def permissions(self, session_id):
        self.session(session_id)
        return []

    def permission_reply(self, session_id, request_id, decision):
        self.session(session_id)

    def prompt(self, session_id, message_id, text):
        self.session(session_id)
        self.prompts.append((session_id, message_id, text))


class RoomsTestCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        (root / "one.md").write_text("# One\n", encoding="utf-8")
        config = Config(
            socket_path=root / "rooms.sock",
            database_path=root / "rooms.sqlite3",
            opencode_url="http://127.0.0.1:4096",
            opencode_password_file=None,
            owner="room1",
            members=("user1", "user2"),
            projects={"main": root},
        )
        self.server = RoomsServer(config, FakeOpenCode())
        self.server.opencode.sessions["ses_a"]["location"] = {"directory": str(root)}

    def tearDown(self):
        self.server.store.close()
        self.temp.cleanup()

    def call(self, actor, op, **input):
        return self.server.dispatch(actor, {"v": 1, "requestId": "r", "op": op, "input": input})


class RoomsTests(RoomsTestCase):
    def test_owner_shares_and_member_sees_only_shared_room(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")
        self.assertEqual(self.call("user1", "rooms.list")[0]["id"], room["id"])
        with self.assertRaises(RoomsError):
            self.call("user2", "rooms.get", roomId=room["id"])

    def test_send_is_idempotent(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")
        first = self.call("user1", "chat.send", roomId=room["id"], nonce="n", text="hello")
        again = self.call("user1", "chat.send", roomId=room["id"], nonce="n", text="hello")
        self.assertEqual(first["message_id"], again["message_id"])
        self.assertEqual(len(self.server.opencode.prompts), 1)

    def test_stale_spec_is_rejected(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        lease = self.call("room1", "specs.acquire", projectId="main", path="one.md", roomId=room["id"])
        read = self.call("room1", "specs.read", projectId="main", path="one.md", roomId=room["id"])
        with self.assertRaises(RoomsError) as error:
            self.call(
                "room1", "specs.save", projectId="main", path="one.md", roomId=room["id"],
                token=lease["token"], generation=lease["generation"],
                baseVersion="stale", text="# Changed\n",
            )
        self.assertEqual(error.exception.code, "STALE_VERSION")
        saved = self.call(
            "room1", "specs.save", projectId="main", path="one.md", roomId=room["id"],
            token=lease["token"], generation=lease["generation"],
            baseVersion=read["version"], text="# Changed\n",
        )
        self.assertEqual(saved["text"], "# Changed\n")

    def test_path_escape_and_non_member_are_rejected(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        with self.assertRaises(RoomsError):
            self.call("user1", "rooms.get", roomId=room["id"])
        with self.assertRaises(RoomsError):
            self.call("room1", "specs.read", projectId="main", path="../one.md", roomId=room["id"])


if __name__ == "__main__":
    unittest.main()
