import base64
import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.errors import RoomsError
from rooms.opencode import OpenCode, conversation


class AdapterTests(unittest.TestCase):
    def test_local_proxy_does_not_send_credentials_or_follow_redirects(self):
        for url in ("http://example.com:3000", "http://127.0.0.1:3000@other", "http://127.0.0.1:0"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                OpenCode(url, password=None)
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                requests.append((self.path, self.headers.get("Authorization")))
                if self.path.endswith("/redirect"):
                    self.send_response(302)
                    self.send_header("Location", "/api/session/other")
                    self.end_headers()
                else:
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"data":{"id":"ses_test"}}')

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                adapter = OpenCode(f"http://127.0.0.1:{server.server_port}", password=None)
                self.assertEqual(adapter.session("ses_test"), {"id": "ses_test"})
                with self.assertRaises(RoomsError):
                    adapter.session("redirect")
                self.assertEqual(requests, [("/api/session/ses_test", None), ("/api/session/redirect", None)])
            finally:
                server.shutdown()
                worker.join()

    def test_history_keeps_valid_text_around_malformed_blocks(self):
        messages: list[dict] = [
            {"id": "m1", "type": "user", "text": "Question"},
            {"type": "user", "text": {"internal": "metadata"}},
            {"type": "assistant", "content": None},
            {"type": "assistant", "content": "not a list"},
            {"id": "m2", "type": "assistant", "content": [
                {"type": "text", "text": "First"}, None, {"type": "text"},
                {"type": "text", "text": 42}, {"type": "tool", "text": "private"},
                {"type": "text", "text": "Last"},
            ]},
        ]
        self.assertEqual(conversation(messages), [
            {"id": "m1", "role": "user", "text": "Question"},
            {"id": "m2", "role": "assistant", "text": "First\nLast"},
        ])

    def test_empty_password_is_rejected(self):
        for password in ("", "  \n"):
            with self.subTest(password=password), self.assertRaises(ValueError):
                OpenCode("http://localhost", password=password)

    def test_acknowledgement_and_reconciliation_match_exact_message_id(self):
        adapter = OpenCode("http://localhost", password="test-only")
        payloads: list[object] = [None, {"data": []}, {"data": {"id": "msg_other"}}]
        for payload in payloads:
            with patch.object(adapter, "request", return_value=payload), self.assertRaises(RoomsError):
                adapter.prompt("ses_a", "msg_expected", "hello")
        with patch.object(adapter, "request", side_effect=[
            RoomsError("NOT_FOUND"), {"data": [{"id": "msg_expected"}]},
        ]):
            self.assertTrue(adapter.reconcile("ses_a", "msg_expected"))
        with patch.object(adapter, "request", return_value={"data": {"id": "msg_other"}}):
            self.assertFalse(adapter.reconcile("ses_a", "msg_expected"))

    def test_v264_response_envelopes_and_prompt(self):
        requests = []
        authorizations = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                authorizations.append(self.headers.get("Authorization"))
                requests.append(self.path)
                data = [{"id": "new"}, {"id": "old"}] if "/message?" in self.path else []
                body = json.dumps({"data": data, "cursor": {}}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                authorizations.append(self.headers.get("Authorization"))
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append(body)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"data": {"id": body["id"]}}).encode())

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        worker = threading.Thread(target=server.serve_forever)
        worker.start()
        try:
            adapter = OpenCode(f"http://127.0.0.1:{server.server_port}", password="test-only\n")
            self.assertEqual(adapter.messages("ses_test"), [{"id": "old"}, {"id": "new"}])
            self.assertEqual(adapter.permissions("ses_test"), [])
            self.assertEqual(adapter.forms("ses_test"), [])
            self.assertEqual(requests, [
                "/api/session/ses_test/message?limit=100&order=desc",
                "/api/session/ses_test/permission",
                "/api/session/ses_test/form",
            ])
            adapter.prompt("ses_test", "msg_test", "hello")
            self.assertEqual(requests[-1], {"id": "msg_test", "text": "hello"})
            token = base64.b64encode(b"opencode:test-only").decode()
            self.assertEqual(authorizations, [f"Basic {token}"] * len(requests))
        finally:
            server.shutdown()
            worker.join()
            server.server_close()
