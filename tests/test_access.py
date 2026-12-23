import json
import socket
import sys
import threading
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.errors import RoomsError
from rooms.identity import Identity
from tests.test_rooms import RoomsTestCase


class AccessTests(RoomsTestCase):
    def test_each_frame_checks_peer_uid_against_current_directory(self):
        peers = [self.server.owner, Identity(9999, "room1"), Identity(9999, "user1")]
        client, server = socket.socketpair()
        with client, server, patch("rooms.transport.peer_identity", side_effect=peers):
            client.sendall(b'{"v":1,"requestId":"x","op":"me"}\n' * len(peers))
            client.shutdown(socket.SHUT_WR)
            self.server._connection(server)
            with client.makefile("rb") as stream:
                self.assertEqual(json.loads(stream.readline())["data"]["role"], "owner")
                for _ in range(2):
                    self.assertEqual(json.loads(stream.readline())["error"]["code"], "FORBIDDEN")

    def test_owner_directory_and_atomic_multi_invite(self):
        room = self.share_room()
        args = {"roomId": room["id"], "revision": room["revision"]}
        self.assertEqual(self.call("room1", "users.list"), [
            {"username": "user1", "suspended": False}, {"username": "user2", "suspended": False}])
        for op in ("users.list", "users.get", "users.suspend", "users.reactivate", "audit.list", "rooms.invite"):
            with self.subTest(op=op), self.assertRaises(RoomsError):
                self.call("user1", op, username="user2", role="owner", **args)
        with self.assertRaises(RoomsError):
            self.call("room1", "rooms.invite", usernames=["user1", "unknown"], **args)
        self.assertEqual(self.call("user1", "rooms.list"), [])
        self.call("room1", "rooms.invite", usernames=["user1", "user2"], **args)
        self.assertEqual(self.call("room1", "users.get", username="user2")["projects"], ["main"])
        with self.assertRaises(RoomsError):
            self.call("room1", "rooms.leave", **args)
        self.call("user1", "rooms.leave", username="user2", **args)
        self.assertEqual(self.call("user1", "projects.list"), [])
        self.assertEqual(len(self.call("user2", "rooms.list")), 1)

    def test_suspend_releases_leases_and_reactivation_requires_fresh_invite(self):
        args = {"roomId": self.share_room("user1")["id"]}
        self.call("user1", "specs.acquire", projectId="main", path="one.md", **args)
        self.call("room1", "users.suspend", username="user1")
        for op in ("me", "projects.list", "chat.history", "rooms.list", "notifications.list"):
            with self.assertRaises(RoomsError):
                self.call("user1", op, **args)
        for op in ("rooms.invite", "users.suspend"):
            with self.assertRaises(RoomsError):
                self.call("room1", op, username="room1" if op == "users.suspend" else "user1", **args)
        self.call("room1", "specs.acquire", projectId="main", path="one.md", **args)
        self.call("room1", "users.reactivate", username="user1")
        self.assertEqual(self.call("user1", "rooms.list"), [])
        self.assertIn("users.suspend", {r["action"] for r in self.call("room1", "audit.list")})

    def test_loss_of_group_during_chat_and_uid_reuse(self):
        self.server.access.config = replace(self.server.config, member_groups=("team",), members=())
        self.enterContext(patch("rooms.identity.grp.getgrnam", return_value=SimpleNamespace(gr_gid=40)))
        gids = [40]
        self.enterContext(patch("rooms.identity.os.getgrouplist", return_value=gids))
        room = self.share_room("user1")

        def delayed_messages(_):
            gids.clear()
            return []

        with patch.object(self.upstream, "messages", side_effect=delayed_messages), self.assertRaises(RoomsError):
            self.call("user1", "chat.history", roomId=room["id"])
        gids.append(40)
        self.assertEqual(self.call("user1", "rooms.list"), [])
        self.share_room("user1")
        self.accounts["user1"].pw_uid += 10
        self.assertEqual(self.call("user1", "projects.list"), [])
        self.assertEqual(self.call("user1", "notifications.list"), [])

    def test_notifications_belong_to_recipient(self):
        self.share_room("user1")
        notice, = self.call("user1", "notifications.list")
        self.call("user2", "notifications.read", id=notice["id"])
        self.assertEqual(self.call("user1", "notifications.list"), [notice])
        self.call("user1", "notifications.read", id=notice["id"])
        self.assertTrue(self.call("user1", "notifications.list")[0]["seen"])

    def test_idle_service_retires_access_even_if_member_cannot_connect(self):
        self.share_room("user1")
        observed = threading.Event()

        def removed(_config, name):
            if name == "user1":
                observed.set()

        def idle(_path, _handler):
            self.assertTrue(observed.wait(timeout=2))

        with patch("rooms.access.identity.member_uid", side_effect=removed), \
                patch("rooms.access.RECONCILE_SECONDS", 0.01), patch("rooms.transport.serve", idle):
            self.server.serve()
        self.assertEqual(self.call("user1", "rooms.list"), [])
