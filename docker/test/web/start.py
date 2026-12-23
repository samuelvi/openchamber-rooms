"""Disposable Linux fixture with two offline agents and five Web accounts."""
import base64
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

sys.path.insert(0, "/opt/rooms")
sys.path.insert(0, "/opt/rooms/server")
from docker.test.web.continuity import check_transfer
from rooms.errors import RoomsError
from rooms.opencode import OpenCode

OWNER = Path("/home/room1")
ACCOUNTS = ("room1", "user1", "user2", "user3", "user4")
MODEL_PORT = 5100
SOCKET = Path("/run/openchamber-rooms/rooms.sock")
ZIP = Path("/opt/packages/rooms-web.zip")
BRIDGE = "/opt/rooms/deploy/project-bridge.mjs"
PROJECTS = {
    "A": ("Catálogo", "Mostrar el nombre, precio y disponibilidad de cada producto."),
    "B": ("Pedidos", "Mostrar el número de pedido, su estado y la fecha prevista de entrega."),
}
children: list[subprocess.Popen] = []


def fixture_reply(body):
    """Request a fixed, non-user-programmable check from the real OpenCode shell tool."""
    messages = body.get("messages", [])
    last = messages[-1] if messages else {}
    text = "Rooms test reply"
    if last.get("role") == "tool":
        result = str(last.get("content"))
        text = next((line for line in ("A OK / B BLOCKED", "B OK / A BLOCKED") if line in result),
                    "Isolation check failed")
    elif last.get("role") == "user" and "CHECK ISOLATION" in str(last.get("content")):
        tools = {tool["function"]["name"]: tool["function"] for tool in body.get("tools", [])}
        name = next((key for key in ("shell", "bash") if key in tools), None)
        if name:
            args = {"command": "python3 /opt/rooms/docker/test/web/probe.py",
                    "description": "Check access to the two synthetic projects"}
            function = {"name": name, "arguments": json.dumps(args)}
            call = {"id": "call_" + secrets.token_hex(8), "type": "function", "function": function}
            return {"role": "assistant", "tool_calls": [call]}, "tool_calls"
        text = "Isolation tool unavailable"
    return {"role": "assistant", "content": text}, "stop"


class Model(BaseHTTPRequestHandler):
    """Local provider. Only the synthetic isolation check asks for a tool."""
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(200)
        streaming = body.get("stream")
        self.send_header("Content-Type", "text/event-stream" if streaming else "application/json")
        self.end_headers()
        reply, finish = fixture_reply(body)
        common = {"id": "chatcmpl-" + secrets.token_hex(8), "model": "fixture", "created": int(time.time())}
        if not streaming:
            result = dict(common, object="chat.completion", choices=[{"index": 0, "message": reply, "finish_reason": finish}])
            self.wfile.write(json.dumps(result).encode())
            return
        if finish == "tool_calls":
            reply["tool_calls"][0]["index"] = 0
        chunks: list[tuple[dict, str | None]] = [(reply, None), ({}, finish)]
        for delta, reason in chunks:
            chunk = dict(common, object="chat.completion.chunk", choices=[{"index": 0, "delta": delta, "finish_reason": reason}])
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")


def launch(user, args, **extra):
    account = pwd.getpwnam(user)
    env = dict(PATH=os.environ["PATH"], HOME=account.pw_dir, USER=user, LANG="C.UTF-8", **extra)
    child = subprocess.Popen(args, user=user, group=account.pw_gid, extra_groups=os.getgrouplist(user, account.pw_gid),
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


def register_projects(request):
    settings = request("GET", "/api/config/settings")
    existing = {p["path"] for p in settings.get("projects") or []}
    additions = []
    for key, (title, _) in PROJECTS.items():
        path = str(OWNER / key)
        if path not in existing:
            project_id = "path_" + base64.urlsafe_b64encode(path.encode()).decode().rstrip("=")
            additions.append({"id": project_id, "path": path, "label": f"Proyecto {key} · {title}",
                              "labelSource": "manual"})
    if additions:
        changes: dict[str, object] = {"projects": additions}
        if not existing and not settings.get("activeProjectId"):
            changes["activeProjectId"] = additions[0]["id"]
        request("PUT", "/api/config/settings", json.dumps(changes).encode())


def install(web, password, *, owner):
    browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(method, path, data=None, kind="application/json"):
        req = urllib.request.Request(web + path, data, method=method,
                                     headers={"Content-Type": kind, "Origin": web})
        with browser.open(req, timeout=10) as result:
            return json.loads(result.read() or b"{}")
    wait_for(lambda: request("GET", "/health") is not None, web)
    request("POST", "/auth/session", json.dumps({"password": password}).encode())
    # Members access shared files through Rooms, never through native project paths.
    if owner:
        register_projects(request)
    uploaded = request("POST", "/api/guests/upload?replace=true", ZIP.read_bytes(), "application/octet-stream")
    guest = uploaded.get("guest", uploaded)
    request("PUT", f"/api/guests/{guest['id']}/capabilities", b'{"granted":["service"]}')


def start_model():
    model = ThreadingHTTPServer(("127.0.0.1", MODEL_PORT), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()


def start_opencode(user, port, password):
    config = Path("/home") / user / "opencode.json"
    write(config, {"model": "local/fixture", "permissions": [
        {"action": "shell", "resource": "python3 /opt/rooms/docker/test/web/probe.py", "effect": "allow"},
    ], "providers": {"local": {
        "name": "Local", "package": "@opencode/ai/providers/openai-compatible",
        "settings": {"baseURL": f"http://127.0.0.1:{MODEL_PORT}/v1", "apiKey": "fixture"},
        "models": {"fixture": {"name": "Fixture", "limit": {"context": 32768, "output": 8192}}},
    }}}, user)
    launch(user, ["opencode", "serve", "--port", str(port)], OPENCODE_CONFIG=str(config),
           OPENCODE_SERVER_PASSWORD=password)
    client = OpenCode(f"http://127.0.0.1:{port}", password)
    wait_for(lambda: client.request("GET", "/api/session?limit=1") is not None, "OpenCode")


def worker(key):
    start_model()
    root = OWNER / key
    api = Path(f"/run/agent-{key}")
    for directory in (root, root / "specs", api):
        if directory.is_symlink():
            raise RuntimeError("unexpected link in worker setup")
        directory.mkdir(exist_ok=True)
        directory.chmod(0o700)
        os.chown(directory, pwd.getpwnam("room1").pw_uid, -1)
    write(root / "specs" / "note.md", f"Project {key}\n")
    title, description = PROJECTS[key]
    brief = root / "specs" / "proyecto.md"
    if not brief.exists() and not brief.is_symlink():
        write(brief, f"# Proyecto {key} · {title}\n\n{description}\n\n"
              f"## Prueba de colaboración\n\nEdita note.md en la Sala {key} y comprueba el cambio "
              "desde la cuenta del propietario.\n")
    write(root / "marker", key)
    write(root / "action.py", f"print('Executed {key}')")
    password = secrets.token_urlsafe(32)
    write(api / "password", password)
    bridge = api / "api.sock"
    bridge.unlink(missing_ok=True)
    launch("room1", ["node", BRIDGE, "worker", str(bridge), "4096"])
    wait_for(bridge.is_socket, "agent socket")
    # Keep the agent from replacing paths in the directory shared with the controller.
    os.chown(api, 0, 0)
    api.chmod(0o711)
    start_opencode("room1", 4096, password)
    Path("/run/agent-ready").touch()
    while all(child.poll() is None for child in children):
        time.sleep(0.5)
    raise RuntimeError("agent stopped")


def check_member_access():
    for key in ("A", "B"):
        api = Path(f"/run/agent-{key}")
        for path in (OWNER / key, api / "api.sock", api / "password"):
            if os.access(path, os.R_OK) or os.access(path, os.W_OK):
                raise RuntimeError(f"unexpected direct access to {path} by UID {os.getuid()}")


def main():
    start_model()
    projects = {}
    clients = {}
    for key in ("A", "B"):
        root = OWNER / key
        api = Path(f"/run/agent-{key}")
        secret = (api / "password").read_text()
        if key == "A":  # Only the owner's native Web chat needs a TCP endpoint.
            launch("room1", ["node", BRIDGE, "controller", str(api / "api.sock"), "4096"])
        client = OpenCode(api / "api.sock", secret)
        wait_for(lambda client=client: client.request("GET", "/api/session?limit=1") is not None, key)
        clients[key] = client
        projects[key] = {"directory": str(root), "specs": str(root / "specs"), "opencode_socket": str(api / "api.sock"),
                         "label": f"Proyecto {key} · {PROJECTS[key][0]}",
                         "opencode_password_file": str(api / "password")}
    write(OWNER / "rooms.json", {"owner": "room1", "members": ["user3"], "member_groups": ["reviewers"],
          "access_requests": {"enabled": True}, "socket_path": str(SOCKET),
          "database_path": "rooms.db", "projects": projects})
    for i, user in enumerate(ACCOUNTS):
        port = 4096 + i
        secret = secrets.token_urlsafe(32) if i else Path("/run/agent-A/password").read_text()
        if i:
            gid = pwd.getpwnam(user).pw_gid
            subprocess.run([sys.executable, __file__, "check-member"], user=user, group=gid,
                           extra_groups=os.getgrouplist(user, gid), check=True)
            start_opencode(user, port, secret)
            if user == "user3" and os.environ.get("ROOMS_TEST_TRANSFER") == "1":
                check_transfer(OpenCode(f"http://127.0.0.1:{port}", secret), clients["A"], OWNER / "A", wait_for)
        origin = f"http://127.0.0.1:{port}"
        # Public fixture value for the loopback demo only. OpenCode credentials stay random.
        ui_password = "rooms-demo" if os.environ.get("ROOMS_DEV_DEMO") == "1" else secrets.token_urlsafe(24)
        write(Path(f"/run/web-{3101 + i}"), ui_password, "root")
        launch(user, ["openchamber", "serve", "--foreground", "--port", str(3101 + i), "--host", "0.0.0.0"],
               OPENCODE_HOST=origin, OPENCODE_SKIP_START="true", OPENCODE_PASSWORD=secret,
               OPENCHAMBER_UI_PASSWORD=ui_password, ROOMS_WEB_SOCKET=str(SOCKET) if i else "")

    ids = []
    for project, title in [("A", "Review A"), ("A", "Other A"), ("B", "Review B"), ("B", "Other B")]:
        data = {"title": title, "location": {"directory": str(OWNER / project)}}
        ids.append(clients[project].request("POST", "/api/session", data)["data"]["id"])
    write(OWNER / "sessions.json", ids)
    client = clients["A"]
    client.prompt(ids[0], "msg_" + secrets.token_hex(16), "Native marker")
    wait_for(lambda: any(m.get("type") == "assistant" for m in client.messages(ids[0])), "model response")
    args = ["python3", "/opt/rooms/roomsctl", "serve", "--config", "rooms.json"]
    rooms = launch("room1", args)
    Path("/run/rooms.pid").write_text(str(rooms.pid))
    wait_for(SOCKET.is_socket, "Rooms socket")
    for port in range(3101, 3101 + len(ACCOUNTS)):
        install(f"http://127.0.0.1:{port}", Path(f"/run/web-{port}").read_text(), owner=port == 3101)
    Path("/run/web-ready").touch()
    web = json.loads(Path("/usr/local/lib/node_modules/@openchamber/web/package.json").read_text())
    print(f"Ready: OpenChamber Web {web['version']} / OpenCode 2.6.4 / {', '.join(ACCOUNTS)}")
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
    if sys.argv[1:] == ["check-member"]:
        check_member_access()
    elif len(sys.argv) > 1:
        worker(sys.argv[1])
    else:
        main()
