import base64
import http.client
import json
import re
import socket
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

from .config import is_loopback_proxy
from .errors import RoomsError
from .limits import MAX_CHAT_BYTES, MAX_MESSAGE_BYTES, MAX_UPSTREAM_BYTES

REQUEST_TIMEOUT_SECONDS = 10
HISTORY_LIMIT = 100
SESSION_PAGE_SIZE = 50
MAX_SESSION_PAGES = 5
HTTP_ERROR_CODES = {400: "INVALID", 404: "NOT_FOUND", 409: "ALREADY_RESOLVED"}


def conversation(messages: list[dict]) -> list[dict]:
    """Expose chat text only. Tool results, internal events and provider data stay upstream."""
    result = []
    remaining = MAX_CHAT_BYTES
    for message in reversed(messages):
        role = message.get("type")
        if role == "user":
            text = message.get("text")
        elif role == "assistant":
            content = message.get("content")
            if not isinstance(content, list):
                continue
            text = "\n".join(
                part["text"] for part in content
                if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
            )
        else:
            continue
        if not isinstance(text, str) or not text:
            continue
        encoded = text.encode()
        if len(encoded) > MAX_MESSAGE_BYTES:
            text = encoded[:MAX_MESSAGE_BYTES].decode(errors="ignore") + "\n[truncated]"
        item = {"id": message.get("id"), "role": role, "text": text}
        remaining -= len(json.dumps(item, ensure_ascii=False).encode())
        if remaining < 0:
            break
        result.append(item)
    return list(reversed(result))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, host, socket_path: Path, **options):
        super().__init__(host, **options)
        self.socket_path = socket_path

    def connect(self):
        if self.socket_path.is_symlink() or not self.socket_path.is_socket():
            raise OSError("project socket unavailable")
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.socket_path))


class _UnixHandler(urllib.request.HTTPHandler):
    def __init__(self, path: Path):
        super().__init__()
        self.path = path

    def http_open(self, req):
        def connect(host, **options):
            return _UnixConnection(host, self.path, **options)
        return self.do_open(connect, req)


class OpenCode:
    def __init__(self, base_url: str | Path, password: str | None, timeout: float = REQUEST_TIMEOUT_SECONDS):
        # A Path always uses the private Unix socket, including after a worker disconnect.
        self.base_url = "http://localhost" if isinstance(base_url, Path) else base_url
        self.timeout = timeout
        self._authorization: str | None = None
        if password is None:
            if isinstance(base_url, Path) or not is_loopback_proxy(base_url):
                raise ValueError("OpenChamber proxy must be on loopback")
        else:
            password = password.strip()
            if not password:
                raise ValueError("OpenCode password is required")
            token = base64.b64encode(f"opencode:{password}".encode()).decode()
            self._authorization = f"Basic {token}"
        handlers = [_UnixHandler(base_url)] if isinstance(base_url, Path) else []
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect(), *handlers)

    @staticmethod
    def identifier(value):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", value):
            raise RoomsError("INVALID", "invalid OpenCode identifier")
        return value

    @staticmethod
    def data(payload, expected=list):
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), expected):
            raise RoomsError("OFFLINE", "unexpected OpenCode response")
        if expected is list and not all(isinstance(item, dict) for item in payload["data"]):
            raise RoomsError("OFFLINE", "unexpected OpenCode list")
        return payload["data"]

    def request(self, method: str, path: str, body=None):
        if not path.startswith("/api/") or "://" in path or ".." in path:
            raise RoomsError("INVALID", "invalid OpenCode path")
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Accept": "application/json", "Content-Type": "application/json"},
        )
        if self._authorization:
            request.add_unredirected_header("Authorization", self._authorization)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                payload = response.read(MAX_UPSTREAM_BYTES + 1)
                if len(payload) > MAX_UPSTREAM_BYTES:
                    raise RoomsError("OFFLINE", "OpenCode response too large")
                return json.loads(payload) if payload else None
        except urllib.error.HTTPError as error:
            code = HTTP_ERROR_CODES.get(error.code, "OFFLINE")
            error.close()
            raise RoomsError(code, f"OpenCode returned HTTP {error.code}") from error
        except (OSError, http.client.HTTPException, ValueError) as error:
            raise RoomsError("OFFLINE", "OpenCode is unavailable or returned invalid JSON") from error

    def _session_path(self, session_id: str) -> str:
        return f"/api/session/{self.identifier(session_id)}"

    def _get_list(self, path: str) -> list[dict]:
        return self.data(self.request("GET", path))

    def session(self, session_id):
        session = self.data(self.request("GET", self._session_path(session_id)), dict)
        if session.get("id") != session_id:
            raise RoomsError("OFFLINE", "unexpected OpenCode session")
        return session

    def sessions(self, directory: str):
        query = urlencode({"directory": directory, "archived": "false", "parentID": "null",
                           "order": "desc", "limit": SESSION_PAGE_SIZE})
        # A cursor carries the original filters; never accept one from the browser.
        for _ in range(MAX_SESSION_PAGES):
            page = self.request("GET", f"/api/session?{query}")
            yield from self.data(page)
            cursor = (page.get("cursor") or {}).get("next")
            if not cursor:
                break
            query = urlencode({"cursor": cursor})

    def messages(self, session_id):
        # Show a bounded recent window, oldest first within that window.
        path = f"{self._session_path(session_id)}/message?limit={HISTORY_LIMIT}&order=desc"
        return list(reversed(self._get_list(path)))

    def prompt(self, session_id, message_id, text):
        payload = self.request(
            "POST", f"{self._session_path(session_id)}/prompt",
            {"id": message_id, "text": text},
        )
        if self.data(payload, dict).get("id") != message_id:
            raise RoomsError("OFFLINE", "OpenCode did not confirm the submitted message ID")
        return payload

    def permission_reply(self, session_id, request_id, decision):
        path = f"{self._session_path(session_id)}/permission/{self.identifier(request_id)}/reply"
        return self.request("POST", path, {"decision": decision})

    def permissions(self, session_id):
        return self._get_list(f"{self._session_path(session_id)}/permission")

    def forms(self, session_id):
        return self._get_list(f"{self._session_path(session_id)}/form")

    def form_reply(self, session_id, form_id, answer):
        path = f"{self._session_path(session_id)}/form/{self.identifier(form_id)}/reply"
        return self.request("POST", path, {"answer": answer})

    def reconcile(self, session_id, message_id):
        path = self._session_path(session_id)
        message_id = self.identifier(message_id)
        try:
            payload = self.request("GET", f"{path}/message/{message_id}")
            return self.data(payload, dict).get("id") == message_id
        except RoomsError as error:
            if error.code != "NOT_FOUND":
                raise
        inbox = self._get_list(f"{path}/inbox")
        return any(item.get("id") == message_id for item in inbox)
