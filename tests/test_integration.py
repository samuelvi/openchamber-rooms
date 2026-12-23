import concurrent.futures
import json
import os
import pwd
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))

from rooms.errors import RoomsError
from rooms.limits import MAX_FRAME
from rooms.server import PROTOCOL_VERSION, RoomsServer
from tests.test_rooms import RoomsTestCase

ROOT = Path(__file__).resolve().parents[1]


class ConsistencyTests(RoomsTestCase):
    def test_reacquire_and_renew_keep_generation_until_expiry(self):
        room = self.share_room("user1")
        args = {"roomId": room["id"], "projectId": "main", "path": "one.md"}
        with patch("rooms.storage.time.time", return_value=1000) as clock:
            first = self.call("room1", "specs.acquire", **args)
            self.assertEqual(first.keys(), {"token", "generation", "expiresAt"})
            self.assertEqual(first["expiresAt"], 1090)
            clock.return_value = 1010
            again = self.call("room1", "specs.acquire", **args)
            self.assertEqual(again, {**first, "expiresAt": 1100})
            clock.return_value = 1095
            renewed = self.call("room1", "specs.renew", **args, token=first["token"])
            self.assertEqual(renewed, {**first, "expiresAt": 1185})
            clock.return_value = renewed["expiresAt"]
            next_lease = self.call("user1", "specs.acquire", **args)
            self.assertEqual(next_lease["generation"], first["generation"] + 1)
            self.assertNotEqual(next_lease["token"], first["token"])

    def test_expired_lease_and_revoked_save_are_rejected(self):
        room = self.share_room("user1")
        args = {"roomId": room["id"], "projectId": "main", "path": "one.md"}
        lease = self.call("user1", "specs.acquire", **args)
        with patch("rooms.storage.time.time", return_value=lease["expiresAt"] + 1), self.assertRaises(RoomsError):
            self.call("user1", "specs.renew", **args, token=lease["token"])
        version = self.call("user1", "specs.read", **args)["version"]
        self.call("room1", "rooms.revoke", roomId=room["id"], username="user1")
        with self.assertRaises(RoomsError):
            self.call("user1", "specs.save", **args, token=lease["token"],
                      generation=lease["generation"], baseVersion=version, text="forbidden")
        self.assertEqual((self.server.config.projects["main"] / "one.md").read_text(), "# One\n")

    def test_cancel_before_dispatch_and_revoke_during_dispatch(self):
        room = self.share_room()
        store = self.server.store
        with store.lock, store.db:
            store._prepare_submission(room["id"], "room1", "cancel", "hello")
        self.call("room1", "chat.cancel", roomId=room["id"], nonce="cancel")
        with self.assertRaises(RoomsError):
            self.call("room1", "chat.send", roomId=room["id"], nonce="cancel", text="hello")
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")

        def revoke_while_sending(*args):
            self.call("room1", "rooms.revoke", roomId=room["id"], username="user1")

        self.upstream.prompt = revoke_while_sending
        with self.assertRaises(RoomsError):
            self.call("user1", "chat.send", roomId=room["id"], nonce="revoke", text="hello")
        saved = self.server.store.submission_by_nonce(room["id"], "room1", "revoke")
        self.assertEqual(saved["state"], "accepted")

    @unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux required")
    def test_malformed_and_oversized_frames(self):
        contract = json.loads((ROOT / "contracts/v1.json").read_text())
        self.assertEqual(PROTOCOL_VERSION, contract["version"])
        self.assertEqual(MAX_FRAME, contract["maxBytes"])
        for frame in [b"not-json\n", b"[]" + b" " * MAX_FRAME + b"\n"]:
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
            Store(self.server.config.database_path, self.server.owner)
        self.assertEqual(error.exception.code, "BUSY")

    def test_project_must_belong_to_session_directory(self):
        self.upstream.by_id["ses_a"]["location"] = {"directory": "/unrelated"}
        with self.assertRaises(RoomsError):
            self.share_room()

    def test_interrupted_claim_leaves_no_unsent_submission(self):
        room = self.share_room()
        args = {"roomId": room["id"], "nonce": "interrupted"}
        store = self.server.store
        with patch.object(store, "_transition", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            self.call("room1", "chat.send", **args, text="hello")
        self.assertFalse(self.upstream.prompts)
        with self.assertRaises(RoomsError) as error:
            self.call("room1", "chat.confirm", **args)
        self.assertEqual(error.exception.code, "NOT_FOUND")
        result = self.call("room1", "chat.send", **args, text="hello")
        self.assertEqual(result["state"], "accepted")
        self.assertEqual(len(self.upstream.prompts), 1)
        self.assertEqual(store.db.execute("SELECT COUNT(*) FROM audit WHERE action='chat.send'").fetchone()[0], 1)

    def test_restart_marks_inflight_delivery_uncertain(self):
        room = self.share_room()
        submission, claimed = self.server.store.claim_submission(room["id"], "room1", "restart", "hello")
        self.assertTrue(claimed)
        self.assertEqual(submission["state"], "dispatching")
        self.server.store.db.close()
        self.server.store.process_lock.close()
        self.server = RoomsServer(self.server.config)
        result = self.server.store.submission_by_nonce(room["id"], "room1", "restart")
        self.assertEqual(result["state"], "uncertain")
        self.assertEqual(result["message_id"], submission["message_id"])

    def test_repeated_reopen_keeps_new_members_and_leases(self):
        room = self.share_room()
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

    def test_membership_revoked_while_waiting_for_opencode(self):
        room = self.share_room()

        def delayed_response(session):
            self.call("room1", "rooms.revoke", roomId=room["id"], username="user1")
            return [{"id": "private", "type": "user", "text": "private"}]

        for op, method in [("forms.list", "forms"), ("chat.history", "messages")]:
            with self.subTest(op=op), patch.object(self.upstream, method, delayed_response, create=True):
                self.call("room1", "rooms.invite", roomId=room["id"], username="user1")
                with self.assertRaises(RoomsError) as error:
                    self.call("user1", op, roomId=room["id"])
                self.assertEqual(error.exception.code, "FORBIDDEN")

    def test_only_the_owner_can_review_agent_permissions(self):
        args = {"roomId": self.share_room("user1")["id"]}
        with patch.object(self.upstream, "permissions", create=True, return_value=[{"id": "p"}]) as fetch:
            self.assertEqual(self.call("user1", "requests.list", **args), [])
            fetch.assert_not_called()
            self.assertEqual(self.call("room1", "requests.list", **args), [{"id": "p"}])
        with self.assertRaises(RoomsError) as error:
            self.call("user1", "requests.reply", **args, requestId="p", decision="once")
        self.assertEqual(error.exception.code, "FORBIDDEN")

    def test_reconciliation_is_repeatable_and_never_resends(self):
        room = self.share_room()
        args = {"roomId": room["id"], "nonce": "nonce"}
        with patch.object(self.upstream, "prompt", side_effect=RoomsError("OFFLINE")) as send:
            with self.assertRaises(RoomsError):
                self.call("room1", "chat.send", text="Hello", **args)
            with patch.object(self.upstream, "reconcile", create=True, side_effect=[False, True]) as lookup:
                with self.assertRaises(RoomsError):
                    self.call("room1", "chat.confirm", **args)
                for _ in range(2):
                    self.assertEqual(self.call("room1", "chat.confirm", **args)["state"], "accepted")
                self.assertEqual(lookup.call_count, 2)
            send.assert_called_once()

    def test_history_contains_only_chat_and_does_not_repeat_all_submissions(self):
        room = self.share_room()
        self.upstream.messages = lambda session: [
            {"type": "synthetic", "text": "internal"},
            {"role": "user", "text": "untyped message"},
            {"role": "assistant", "content": [{"type": "text", "text": "untyped reply"}]},
            {"type": "user", "text": "Hello", "files": ["private"]},
            {"type": "assistant", "content": [
                {"type": "reasoning", "text": "internal"}, {"type": "tool", "state": "internal"},
                {"type": "text", "text": "Hi"}, {"type": "text", "text": "there"},
            ]},
        ]
        for i in range(30):
            self.call("room1", "chat.send", roomId=room["id"], nonce=str(i), text="hello")
        history = self.call("room1", "chat.history", roomId=room["id"])
        self.assertEqual([(msg["role"], msg["text"]) for msg in history["messages"]],
                         [("user", "Hello"), ("assistant", "Hi\nthere")])
        self.assertNotIn("internal", json.dumps(history))
        self.assertNotIn("private", json.dumps(history))
        self.assertEqual(len(history["submissions"]), 25)
        self.assertEqual(history["submissions"][-1]["nonce"], "29")

    def test_spec_listing_and_save_preserve_file_mode(self):
        room = self.share_room()
        root = self.server.config.projects["main"]
        (root / "link.md").symlink_to("one.md")
        (root / "binary.md").write_bytes(b"\xff")
        (root / "one.md").chmod(0o640)
        args = {"roomId": room["id"], "projectId": "main"}
        specs = self.call("room1", "specs.list", **args)
        self.assertEqual([spec["name"] for spec in specs], ["one.md"])
        self.assertEqual(specs[0].keys(), {"name", "size", "version"})
        self.assertEqual(self.call("room1", "specs.read", path="one.md", **args),
                         {**specs[0], "text": "# One\n"})
        for path in ["link.md", str(root / "one.md"), "other/../one.md"]:
            with self.assertRaises(RoomsError):
                self.call("room1", "specs.read", path=path, **args)
        lease = self.call("room1", "specs.acquire", path="one.md", **args)
        saved = self.call("room1", "specs.save", path="one.md", **args, **lease,
                          text="updated", baseVersion=specs[0]["version"])
        self.assertEqual(saved, self.call("room1", "specs.read", path="one.md", **args))
        self.assertEqual((root / "one.md").stat().st_mode & 0o777, 0o640)

    def test_save_spec_at_filename_limit(self):
        room = self.share_room()
        root = self.server.config.projects["main"]
        name = "a" * (os.pathconf(root, "PC_NAME_MAX") - len(".md")) + ".md"
        path = root / name
        path.write_text("before")
        args = {"roomId": room["id"], "projectId": "main", "path": name}
        lease = self.call("room1", "specs.acquire", **args)
        version = self.call("room1", "specs.read", **args)["version"]
        saved = self.call("room1", "specs.save", **args, **lease, baseVersion=version, text="after")
        self.assertEqual(saved["name"], name)
        self.assertEqual(path.read_text(), "after")

    def test_invalid_inputs_never_reach_opencode(self):
        room = self.share_room()
        invalid_inputs: list[object] = [None, [], False, {"roomId": room["id"], "text": {}, "nonce": "x"}]
        for invalid in invalid_inputs:
            with self.assertRaises(RoomsError) as error:
                self.server.dispatch(self.server.owner, {"v": 1, "requestId": "x", "op": "chat.send", "input": invalid})
            self.assertEqual(error.exception.code, "INVALID")
        self.assertFalse(self.upstream.prompts)

    def test_share_reopen_and_revocation(self):
        room = self.share_room()
        repeated = self.share_room()
        self.assertEqual(room["id"], repeated["id"])
        self.call("room1", "rooms.invite", roomId=room["id"], username="user1")
        self.call("room1", "rooms.close", roomId=room["id"])
        with self.assertRaises(RoomsError):
            self.share_room()
        self.call("room1", "rooms.reopen", roomId=room["id"])
        with self.assertRaises(RoomsError):
            self.call("user1", "rooms.get", roomId=room["id"])

    def test_concurrent_send_claims_once(self):
        room = self.share_room()
        original = self.upstream.prompt
        entered, release = threading.Event(), threading.Event()

        def delayed(*args):
            entered.set()
            release.wait(5)
            original(*args)

        self.upstream.prompt = delayed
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
        self.assertEqual(len(self.upstream.prompts), 1)
        with self.assertRaises(RoomsError):
            self.call("room1", "chat.cancel", roomId=room["id"], nonce="same")

    def test_uncertain_send_is_not_resent(self):
        room = self.share_room()
        calls = []

        def uncertain(*args):
            calls.append(args)
            raise RoomsError("OFFLINE")

        self.upstream.prompt = uncertain
        with self.assertRaises(RoomsError):
            self.call("room1", "chat.send", roomId=room["id"], nonce="same", text="Hello")
        result = self.call("room1", "chat.send", roomId=room["id"], nonce="same", text="Hello")
        self.assertEqual(result["state"], "uncertain")
        self.assertEqual(len(calls), 1)

    def test_lease_holder_and_concurrent_save(self):
        room = self.share_room("user1")
        args = {"roomId": room["id"], "projectId": "main", "path": "./one.md"}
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
        self.call("room1", "specs.release", **args, token=lease["token"])
        args["path"] = "one.md"
        next_lease = self.call("user1", "specs.acquire", **args)
        self.assertNotEqual(next_lease["token"], lease["token"])

    @unittest.skipUnless(shutil.which("node") and hasattr(socket, "SO_PEERCRED"),
                         "requires Node and Linux")
    def test_real_node_bridge_to_python_socket(self):
        from dataclasses import replace

        self.server.access.config = replace(self.server.config, members=(pwd.getpwuid(os.getuid()).pw_name,))
        path = self.server.config.socket_path
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(str(path))
        listener.listen()
        listener.settimeout(5)

        def accept():
            connection, _ = listener.accept()
            self.server._connection(connection)

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        self.addCleanup(pool.shutdown)
        worker = pool.submit(accept)
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            port = reservation.getsockname()[1]
        environment = dict(os.environ, OPENCHAMBER_SERVICE_PORT=str(port),
                           OPENCHAMBER_SERVICE_TOKEN="test-only",
                           OPENCHAMBER_SERVICE_SOCKETS=json.dumps({"rooms": str(path)}))
        service = ROOT / "extension/service/main.js"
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
            def post(data):
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/rooms", data=data,
                    headers={"Authorization": "Bearer test-only", "Content-Type": "application/json"},
                )
                return urllib.request.urlopen(request, timeout=2)

            payload = json.dumps({"v": 1, "requestId": "test", "op": "me"}).encode()
            for data, status in [(b"\xff", 400), (payload.ljust(MAX_FRAME), 413)]:
                with self.assertRaises(urllib.error.HTTPError) as error:
                    post(data)
                with error.exception as response:
                    self.assertEqual(response.code, status)
                    self.assertEqual(json.load(response)["error"]["code"], "INVALID")
            # The bridge must return the first complete frame while the socket stays open.
            with post(payload.ljust(MAX_FRAME - 1)) as response:
                body = json.load(response)
            self.assertTrue(body["ok"])
            self.assertEqual(body["data"]["username"], pwd.getpwuid(os.getuid()).pw_name)
        finally:
            process.terminate()
            process.communicate(timeout=5)
            listener.close()
        worker.result(timeout=6)
