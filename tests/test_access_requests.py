import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.access_requests import ATTEMPTS_PER_MINUTE, DAY
from rooms.errors import RoomsError
from rooms.server import RoomsServer
from tests.test_rooms import RoomsTestCase


class RequestTests(RoomsTestCase):
    def setUp(self):
        super().setUp()
        self.room = self.share_room()
        self.args = {"roomId": self.room["id"], "revision": self.room["revision"]}
        with self.assertRaises(RoomsError):
            self.call("room1", "accessCodes.create", **self.args)
        self.server.access.config = replace(self.server.config, requests_enabled=True)
        self.code = self.call("room1", "accessCodes.create", **self.args)

    def request(self):
        return self.call("user1", "accessRequests.create", code=self.code["link"], reason="Review", username="user2")

    def test_code_identifies_a_request_without_discovering_the_room(self):
        request = self.request()
        self.assertEqual(self.request(), request)
        self.assertEqual(self.call("user1", "rooms.list"), [])
        self.assertEqual(self.call("user1", "projects.list"), [])
        self.assertEqual(self.call("user2", "accessRequests.list"), [])
        self.assertEqual(self.call("user2", "me")["pendingRequests"], 0)
        self.assertEqual(self.call("user1", "me")["pendingRequests"], 1)
        self.assertEqual(self.call("room1", "me")["pendingRequests"], 1)
        mine, = self.call("user1", "accessRequests.list")
        self.assertFalse({"room_id", "revision", "name", "projects"} & mine.keys())
        pending, = self.call("room1", "accessRequests.list")
        self.assertEqual(pending["username"], "user1")
        self.assertEqual(pending["room_id"], self.room["id"])
        self.assertNotIn(self.code["code"], "\n".join(self.server.store.db.iterdump()))
        for op in ("accessCodes.create", "accessCodes.revoke", "accessRequests.approve",
                   "accessRequests.reject", "accessRequests.cancel"):
            with self.subTest(op=op), self.assertRaises(RoomsError):
                self.call("user2", op, id=request["id"], **self.args)
        self.call("room1", "accessRequests.approve", id=request["id"], **self.args)
        self.assertEqual(self.call("room1", "me")["pendingRequests"], 0)
        self.assertEqual(self.call("user1", "projects.list")[0]["id"], "main")
        self.call("room1", "rooms.revoke", username="user1", **self.args)
        self.assertEqual(self.call("user1", "accessRequests.list")[0]["state"], "approved")
        with self.assertRaises(RoomsError):
            self.call("room1", "accessRequests.approve", id=request["id"], **self.args)

    def test_new_scope_requires_current_revision_and_confirmation(self):
        request = self.request()
        changed = self.call("room1", "rooms.update", name="New", **self.args)
        for revision, confirmed in [(self.room["revision"], True), (changed["revision"], False)]:
            with self.assertRaises(RoomsError) as error:
                self.call("room1", "accessRequests.approve", id=request["id"], revision=revision,
                          confirmChanges=confirmed)
            self.assertEqual(error.exception.code, "STALE_VERSION")
        self.call("room1", "accessRequests.approve", id=request["id"], revision=changed["revision"],
                  confirmChanges=True)

    def test_reject_cancel_expire_rotate_and_revoke(self):
        for actor, op, state in [("room1", "reject", "rejected"), ("user1", "cancel", "cancelled")]:
            key = self.request()["id"]
            result = self.call(actor, f"accessRequests.{op}", id=key)
            self.assertEqual(result["state"], state)
        self.request()
        with patch("time.time", return_value=time.time() + 8 * DAY):
            self.assertEqual(self.call("user1", "accessRequests.list")[0]["state"], "expired")
            with self.assertRaises(RoomsError):
                self.request()
        rotated = self.call("room1", "accessCodes.create", **self.args)
        with self.assertRaises(RoomsError):
            self.request()
        self.code = rotated
        self.call("room1", "accessCodes.revoke", **self.args)
        with self.assertRaises(RoomsError):
            self.request()

    def test_suspension_close_and_delete_invalidate_pending_requests(self):
        self.request()
        self.call("room1", "users.suspend", username="user1")
        self.call("room1", "users.reactivate", username="user1")
        self.request()
        self.call("room1", "rooms.close", **self.args)
        room = self.call("room1", "rooms.reopen", **self.args)
        with self.assertRaises(RoomsError):
            self.request()
        self.code = self.call("room1", "accessCodes.create", **self.args)
        self.request()
        self.call("room1", "rooms.delete", roomId=room["id"], revision=room["revision"])
        self.assertEqual([r["state"] for r in self.call("user1", "accessRequests.list")], ["invalidated"] * 3)

    def test_concurrent_decisions_and_rollback(self):
        key = self.request()["id"]
        with patch.object(self.server.store, "resolve_pending", side_effect=[None, RuntimeError]), \
                self.assertRaises(RuntimeError):
            self.call("room1", "accessRequests.approve", id=key, **self.args)
        self.assertEqual(self.call("user1", "rooms.list"), [])

        def decide(op):
            try:
                return self.call("room1", op, id=key, **self.args)["state"]
            except RoomsError as error:
                return error.code

        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(decide, ["accessRequests.approve", "accessRequests.reject"]))
        self.assertEqual(results.count("NOT_FOUND"), 1)
        self.assertEqual(bool(self.call("user1", "rooms.list")), "approved" in results)

    def test_expiration_takes_precedence_over_closure_and_slow_decisions(self):
        key = self.request()["id"]
        after = time.time() + 8 * DAY
        with patch("time.time", side_effect=[time.time()] + [after] * 10), self.assertRaises(RoomsError):
            self.call("room1", "accessRequests.approve", id=key, **self.args)
        self.assertEqual(self.call("user1", "rooms.list"), [])
        with patch("time.time", return_value=after):
            self.call("room1", "rooms.close", **self.args)
        self.assertEqual(self.call("user1", "accessRequests.list")[0]["state"], "expired")

    def test_repeated_invitation_does_not_change_revision_or_duplicate_notices(self):
        room = self.share_room("user1")
        self.assertEqual(self.share_room("user1"), room)
        self.assertEqual(len(self.call("user1", "notifications.list")), 1)

    def test_rate_limit_survives_restart(self):
        for _ in range(ATTEMPTS_PER_MINUTE):
            with self.assertRaisesRegex(RoomsError, "invalid or expired"):
                self.call("user1", "accessRequests.create", code="unknown")
        config = self.server.access.config
        self.server.store.db.close()
        self.server.store.process_lock.close()
        self.server = RoomsServer(config)
        with self.assertRaisesRegex(RoomsError, "too many"):
            self.request()
        self.call("user2", "accessRequests.create", code=self.code["code"])
        with patch("time.time", return_value=time.time() + 61):
            self.assertEqual(self.request()["state"], "pending")
