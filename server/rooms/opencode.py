from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
from dataclasses import dataclass

from .errors import RoomsError


@dataclass
class OpenCode:
    base_url: str
    password: str | None = None
    timeout: float = 10

    def request(self, method: str, path: str, body=None):
        if not path.startswith("/api/") or "://" in path or ".." in path:
            raise RoomsError("INVALID", "invalid OpenCode path")
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
        if self.password:
            token = base64.b64encode(f"opencode:{self.password}".encode()).decode()
            request.add_header("Authorization", f"Basic {token}")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read()
                return json.loads(payload) if payload else None
        except urllib.error.HTTPError as error:
            raise RoomsError("OFFLINE", f"OpenCode returned HTTP {error.code}")
        except (urllib.error.URLError, TimeoutError) as error:
            raise RoomsError("OFFLINE", "OpenCode is unavailable")

    def session(self, session_id):
        return self.request("GET", f"/api/session/{session_id}")

    def messages(self, session_id):
        return self.request("GET", f"/api/session/{session_id}/message")

    def prompt(self, session_id, message_id, text):
        return self.request(
            "POST", f"/api/session/{session_id}/prompt",
            {"id": message_id, "text": text},
        )

    def permission_reply(self, session_id, request_id, decision):
        return self.request(
            "POST", f"/api/session/{session_id}/permission/{request_id}/reply",
            {"decision": decision},
        )

    def permissions(self, session_id):
        return self.request("GET", f"/api/session/{session_id}/permission")
