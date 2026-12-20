import concurrent.futures
import json
import os
import pwd
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import unittest
from pathlib import Path
from unittest.mock import patch

from tests import test_rooms
from rooms.errors import RoomsError


class ConsistencyTests(unittest.TestCase):
    setUp = test_rooms.RoomsTests.setUp
    tearDown = test_rooms.RoomsTests.tearDown
    call = test_rooms.RoomsTests.call

    def test_expired_lease_and_revoked_save_are_rejected(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")
        args = dict(roomId=room["id"], projectId="main", path="one.md")
        lease = self.call("user1", "specs.acquire", **args)
        with patch("rooms.storage.time.time", return_value=lease["expiresAt"] + 1):
            with self.assertRaises(RoomsError):
                self.call("user1", "specs.renew", **args, token=lease["token"])
        version = self.call("user1", "specs.read", **args)["version"]
        self.call("room1", "rooms.revoke", roomId=room["id"], username="user1")
        with self.assertRaises(RoomsError):
            self.call("user1", "specs.save", **args, token=lease["token"],
                      generation=lease["generation"], baseVersion=version, text="forbidden")
        self.assertEqual((self.server.config.projects["main"] / "one.md").read_text(), "# One\n")

    def test_cancel_before_dispatch_and_revoke_during_dispatch(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.server.store.submission(room["id"], "room1", "cancel", "hello")
        self.call("room1", "chat.cancel", roomId=room["id"], nonce="cancel")
        with self.assertRaises(RoomsError):
            self.call("room1", "chat.send", roomId=room["id"], nonce="cancel", text="hello")
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")

        def revoke_while_sending(*args):
            self.call("room1", "rooms.revoke", roomId=room["id"], username="user1")

        self.server.opencode.prompt = revoke_while_sending
        with self.assertRaises(RoomsError):
            self.call("user1", "chat.send", roomId=room["id"], nonce="revoke", text="hello")
        saved = self.server.store.submission_by_nonce(room["id"], "room1", "revoke")
        self.assertEqual(saved["state"], "accepted")

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux required")
    def test_malformed_and_oversized_frames(self):
        for frame in [b"not-json\n", b"[]" + b" " * (2 * 1024 * 1024) + b"\n"]:
            client, backend = socket.socketpair()
            worker = threading.Thread(target=self.server._connection, args=(backend,))
            worker.start()
            try:
                client.settimeout(3)
                try:
                    client.sendall(frame)
                except BrokenPipeError:
                    pass
                with client.makefile("rb") as stream:
                    reply = json.loads(stream.readline())
                self.assertFalse(reply["ok"])
                self.assertEqual(reply["error"]["code"], "INVALID")
            finally:
                client.close()
                worker.join(4)
            self.assertFalse(worker.is_alive())

    def test_second_database_owner_is_rejected(self):
        from rooms.storage import Store
        with self.assertRaises(RoomsError) as error:
            Store(self.server.config.database_path)
        self.assertEqual(error.exception.code, "BUSY")

    def test_project_must_belong_to_session_directory(self):
        self.server.opencode.sessions["ses_a"]["location"] = {"directory": "/unrelated"}
        with self.assertRaises(RoomsError):
            self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")

    def test_restart_marks_inflight_delivery_uncertain(self):
        from rooms.storage import Store
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.server.store.submission(room["id"], "room1", "restart", "hello")
        self.server.store.transition(room["id"], "room1", "restart", "dispatching")
        self.server.store.close()
        self.server.store = Store(self.server.config.database_path)
        result = self.server.store.submission_by_nonce(room["id"], "room1", "restart")
        self.assertEqual(result["state"], "uncertain")

    def test_repeated_reopen_keeps_new_members_and_leases(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        args = {"roomId": room["id"]}
        self.call("room1", "rooms.close", **args)
        self.call("room1", "rooms.reopen", **args)
        self.call("room1", "rooms.invite", username="user1", **args)
        spec = dict(args, projectId="main", path="one.md")
        lease = self.call("user1", "specs.acquire", **spec)
        self.call("room1", "rooms.reopen", **args)
        renewed = self.call("user1", "specs.renew", token=lease["token"], **spec)
        self.assertEqual(renewed["token"], lease["token"])
        self.assertEqual(renewed["generation"], lease["generation"])

    def test_membership_revoked_while_waiting_for_forms(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")

        def delayed_forms(session):
            self.call("room1", "rooms.revoke", roomId=room["id"], username="user1")
            return [{"id": "frm_test"}]

        self.server.opencode.forms = delayed_forms
        with self.assertRaises(RoomsError) as error:
            self.call("user1", "forms.list", roomId=room["id"])
        self.assertEqual(error.exception.code, "FORBIDDEN")

    def test_reconciliation_is_repeatable_and_never_resends(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        args = dict(roomId=room["id"], nonce="nonce")
        with patch.object(self.server.opencode, "prompt", side_effect=RoomsError("OFFLINE")) as send:
            with self.assertRaises(RoomsError):
                self.call("room1", "chat.send", text="Hello", **args)
            with patch.object(self.server.opencode, "reconcile", create=True, side_effect=[False, True]) as lookup:
                with self.assertRaises(RoomsError):
                    self.call("room1", "chat.confirm", **args)
                for _ in range(2):
                    self.assertEqual(self.call("room1", "chat.confirm", **args)["state"], "accepted")
                self.assertEqual(lookup.call_count, 2)
            send.assert_called_once()

    def test_history_contains_only_chat_and_does_not_repeat_all_submissions(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.server.opencode.messages = lambda session: [
            {"type": "synthetic", "text": "internal"},
            {"type": "user", "text": "Hello", "files": ["private"]},
            {"type": "assistant", "content": [
                {"type": "reasoning", "text": "internal"}, {"type": "tool", "state": "internal"},
                {"type": "text", "text": "Hi"}, {"type": "text", "text": "there"},
            ]},
        ]
        for i in range(30):
            self.call("room1", "chat.send", roomId=room["id"], nonce=str(i), text="hello")
        history = self.call("room1", "chat.history", roomId=room["id"])
        self.assertEqual([msg["text"] for msg in history["messages"]], ["Hello", "Hi\nthere"])
        self.assertNotIn("internal", json.dumps(history))
        self.assertNotIn("private", json.dumps(history))
        self.assertEqual(len(history["submissions"]), 25)
        self.assertEqual(history["submissions"][-1]["nonce"], "29")

    def test_spec_listing_and_save_preserve_file_mode(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        root = self.server.config.projects["main"]
        (root / "link.md").symlink_to("one.md")
        (root / "binary.md").write_bytes(b"\xff")
        (root / "one.md").chmod(0o640)
        args = dict(roomId=room["id"], projectId="main")
        specs = self.call("room1", "specs.list", **args)
        self.assertEqual([spec["name"] for spec in specs], ["one.md"])
        for path in ["link.md", str(root / "one.md"), "other/../one.md"]:
            with self.assertRaises(RoomsError):
                self.call("room1", "specs.read", path=path, **args)
        lease = self.call("room1", "specs.acquire", path="one.md", **args)
        self.call("room1", "specs.save", path="one.md", **args, **lease,
                  text="updated", baseVersion=specs[0]["version"])
        self.assertEqual((root / "one.md").stat().st_mode & 0o777, 0o640)

    def test_invalid_inputs_never_reach_opencode(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        for invalid in [None, [], False, {"roomId": room["id"], "text": {}, "nonce": "x"}]:
            with self.assertRaises(RoomsError) as error:
                self.server.dispatch("room1", {"v": 1, "requestId": "x", "op": "chat.send", "input": invalid})
            self.assertEqual(error.exception.code, "INVALID")
        self.assertFalse(self.server.opencode.prompts)

    def test_share_reopen_and_revocation(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        repeated = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.assertEqual(room["id"], repeated["id"])
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")
        self.call("room1", "rooms.close", roomId=room["id"])
        with self.assertRaises(RoomsError):
            self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.call("room1", "rooms.reopen", roomId=room["id"])
        with self.assertRaises(RoomsError):
            self.call("user1", "rooms.get", roomId=room["id"])

    def test_concurrent_send_claims_once(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        original = self.server.opencode.prompt
        entered, release = threading.Event(), threading.Event()

        def delayed(*args):
            entered.set()
            release.wait(5)
            original(*args)

        self.server.opencode.prompt = delayed
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            first = pool.submit(self.call, "room1", "chat.send",
                                roomId=room["id"], nonce="same", text="Hello")
            try:
                self.assertTrue(entered.wait(2))
                second = self.call("room1", "chat.send",
                                   roomId=room["id"], nonce="same", text="Hello")
                self.assertEqual(second["state"], "dispatching")
            finally:
                release.set()
            self.assertEqual(first.result()["state"], "accepted")
        self.assertEqual(len(self.server.opencode.prompts), 1)
        with self.assertRaises(RoomsError):
            self.call("room1", "chat.cancel", roomId=room["id"], nonce="same")

    def test_uncertain_send_is_not_resent(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        calls = []

        def uncertain(*args):
            calls.append(args)
            raise RoomsError("OFFLINE")

        self.server.opencode.prompt = uncertain
        with self.assertRaises(RoomsError):
            self.call("room1", "chat.send", roomId=room["id"], nonce="same", text="Hello")
        result = self.call("room1", "chat.send", roomId=room["id"], nonce="same", text="Hello")
        self.assertEqual(result["state"], "uncertain")
        self.assertEqual(len(calls), 1)

    def test_lease_holder_and_concurrent_save(self):
        room = self.call("room1", "rooms.share", projectId="main", sessionId="ses_a")
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")
        args = dict(roomId=room["id"], projectId="main", path="./one.md")
        lease = self.call("room1", "specs.acquire", **args)
        with self.assertRaises(RoomsError):
            self.call("user1", "specs.acquire", **args)
        version = self.call("room1", "specs.read", **args)["version"]

        def save(text):
            try:
                self.call("room1", "specs.save", **args, token=lease["token"],
                          generation=lease["generation"], baseVersion=version, text=text)
                return "saved"
            except RoomsError as error:
                return error.code

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            results = list(pool.map(save, ["first", "second"]))
        self.assertCountEqual(results, ["saved", "STALE_VERSION"])

    @unittest.skipUnless(shutil.which("node") and hasattr(socket, "SO_PEERCRED"),
                         "requires Node and Linux")
    def test_real_node_bridge_to_python_socket(self):
        path = self.server.config.socket_path
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(path))
        listener.listen()
        listener.settimeout(5)
        failures = []

        def accept():
            try:
                connection, _ = listener.accept()
                self.server._connection(connection)
            except Exception as error:
                failures.append(error)

        worker = threading.Thread(target=accept)
        worker.start()
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        environment = dict(os.environ, OPENCHAMBER_SERVICE_PORT=str(port),
                           OPENCHAMBER_SERVICE_TOKEN="test-only",
                           OPENCHAMBER_SERVICE_SOCKETS=json.dumps({"rooms": str(path)}))
        service = Path(__file__).resolve().parents[1] / "extension/service/main.js"
        process = subprocess.Popen(["node", str(service)], env=environment,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic() + 5
            while True:
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=.2):
                        break
                except OSError:
                    if process.poll() is not None or time.monotonic() > deadline:
                        self.fail("Node service did not start")
                    time.sleep(.02)
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/rooms",
                data=json.dumps({"v": 1, "requestId": "test", "op": "me"}).encode(),
                headers={"Authorization": "Bearer test-only", "Content-Type": "application/json"},
            )
            # The old EOF-based bridge fails this timeout despite receiving a frame.
            with urllib.request.urlopen(request, timeout=2) as response:
                body = json.load(response)
            self.assertTrue(body["ok"])
            self.assertEqual(body["data"]["username"], pwd.getpwuid(os.getuid()).pw_name)
        finally:
            process.terminate()
            process.communicate(timeout=5)
            worker.join(6)
            listener.close()
        self.assertFalse(failures)
