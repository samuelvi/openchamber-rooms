"""Disposable Linux fixture. Only the two OpenChamber Web ports are published."""
import http.cookiejar
import json
import os
import pwd
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, "/opt/rooms/server")
from rooms.errors import RoomsError
from rooms.opencode import OpenCode

OWNER = Path("/home/room1")
SOCKET = Path("/run/openchamber-rooms/rooms.sock")
ZIP = Path("/opt/packages/rooms-web.zip")
children: list[subprocess.Popen] = []


class Model(BaseHTTPRequestHandler):
    """A fixed text response, with real OpenCode handling storage, routing and turns."""
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        streaming = body.get("stream")
        self.send_header("Content-Type", "text/event-stream" if streaming else "application/json")
        self.end_headers()
        reply = {"role": "assistant", "content": "Rooms test reply"}
        common = {"id": "chatcmpl-" + secrets.token_hex(8), "model": "fixture", "created": int(time.time())}
        if not streaming:
            result = dict(common, object="chat.completion", choices=[{"index": 0, "message": reply, "finish_reason": "stop"}])
            self.wfile.write(json.dumps(result).encode())
            return
        for delta, reason in [(reply, None), ({}, "stop")]:
            chunk = dict(common, object="chat.completion.chunk", choices=[{"index": 0, "delta": delta, "finish_reason": reason}])
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def launch(user, args, **extra):
    account = pwd.getpwnam(user)
    env = dict(PATH=os.environ["PATH"], HOME=account.pw_dir, USER=user, LANG="C.UTF-8", **extra)
    child = subprocess.Popen(args, user=user, group=account.pw_gid, extra_groups=[],
                             env=env, cwd=account.pw_dir, umask=0o077)
    children.append(child)
    return child


def write(path, value, user="room1"):
    path.write_text(value if isinstance(value, str) else json.dumps(value))
    path.chmod(0o600)
    os.chown(path, pwd.getpwnam(user).pw_uid, -1)


def wait_for(check, label):
    deadline = time.monotonic() + 90
    while time.monotonic() < deadline:
        for process in children:
            if process.poll() is not None:
                raise RuntimeError(f"Child {process.pid} exited with {process.returncode}")
        try:
            if check():
                return
        except (OSError, RoomsError):
            pass
        time.sleep(0.4)
    raise TimeoutError(label)


def install(web, password):
    browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(method, path, data=None, kind="application/json"):
        req = urllib.request.Request(web + path, data, method=method,
                                     headers={"Content-Type": kind, "Origin": web})
        with browser.open(req, timeout=10) as result:
            return json.loads(result.read() or b"{}")
    wait_for(lambda: request("GET", "/health") is not None, web)
    request("POST", "/auth/session", json.dumps({"password": password}).encode())
    uploaded = request("POST", "/api/guests/upload?replace=true", ZIP.read_bytes(), "application/octet-stream")
    guest = uploaded.get("guest", uploaded)
    request("PUT", f"/api/guests/{guest['id']}/capabilities", b'{"granted":["service"]}')


def main():
    model = ThreadingHTTPServer(("127.0.0.1", 4100), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    projects = {}
    for key in ["A", "B"]:
        root = OWNER / key
        for directory in (root, root / "specs"):
            directory.mkdir(exist_ok=True)
            os.chown(directory, pwd.getpwnam("room1").pw_uid, -1)
        write(root / "specs" / "note.md", f"Project {key}\n")
        projects[key] = str(root / "specs")

    password = secrets.token_urlsafe(32)
    write(OWNER / "password", password)
    url = "http://127.0.0.1:4096"
    write(OWNER / "rooms.json", {"owner": "room1", "members": ["user1"], "socket_path": str(SOCKET),
          "database_path": "rooms.db", "opencode_url": url, "opencode_password_file": "password", "projects": projects})
    for i, user in enumerate(["room1", "user1"]):
        port = 4096 + i
        secret = password if not i else secrets.token_urlsafe(32)
        config = Path("/home") / user / "opencode.json"
        write(config, {"model": "local/fixture", "providers": {"local": {
            "name": "Local", "package": "@opencode/ai/providers/openai-compatible",
            "settings": {"baseURL": "http://127.0.0.1:4100/v1", "apiKey": "fixture"},
            "models": {"fixture": {"name": "Fixture", "limit": {"context": 32768, "output": 8192}}},
        }}}, user)
        origin = f"http://127.0.0.1:{port}"
        launch(user, ["opencode", "serve", "--port", str(port)], OPENCODE_CONFIG=str(config),
               OPENCODE_SERVER_PASSWORD=secret)
        client = OpenCode(origin, secret)
        wait_for(lambda client=client: client.request("GET", "/api/session?limit=1") is not None, origin)
        # Public fixture value for the loopback demo only. OpenCode credentials stay random.
        ui_password = "rooms-demo" if os.environ.get("ROOMS_DEV_DEMO") == "1" else secrets.token_urlsafe(24)
        write(Path(f"/run/web-{3101 + i}"), ui_password, "root")
        launch(user, ["openchamber", "serve", "--foreground", "--port", str(3101 + i), "--host", "0.0.0.0"],
               OPENCODE_HOST=origin, OPENCODE_SKIP_START="true", OPENCODE_PASSWORD=secret,
               OPENCHAMBER_UI_PASSWORD=ui_password)

    client = OpenCode(url, password)
    ids = []
    for project, title in [("A", "Review A"), ("A", "Other A"), ("B", "Review B")]:
        data = {"title": title, "location": {"directory": str(OWNER / project)}}
        ids.append(client.request("POST", "/api/session", data)["data"]["id"])
    write(OWNER / "sessions.json", ids)
    client.prompt(ids[0], "msg_" + secrets.token_hex(16), "Native marker")
    wait_for(lambda: any(m.get("type") == "assistant" for m in client.messages(ids[0])), "model response")
    args = ["python3", "/opt/rooms/roomsctl", "serve", "--config", "rooms.json"]
    rooms = launch("room1", args)
    Path("/run/rooms.pid").write_text(str(rooms.pid))
    wait_for(SOCKET.is_socket, "Rooms socket")
    for port in (3101, 3102):
        install(f"http://127.0.0.1:{port}", Path(f"/run/web-{port}").read_text())
    Path("/run/web-ready").touch()
    print("Ready: OpenChamber Web 2.11.0 / OpenCode 2.6.4 / room1 + user1")
    while True:
        if rooms.poll() is not None:
            children.remove(rooms)
            rooms = launch("room1", args)
            Path("/run/rooms.pid").write_text(str(rooms.pid))
        for child in children:
            if child.poll() is not None:
                raise RuntimeError(f"Child {child.pid} exited")
        time.sleep(0.5)


if __name__ == "__main__":
    main()
