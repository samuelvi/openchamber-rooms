"""Install the verified Rooms ZIP into one authenticated loopback Web instance."""

import argparse
import http.cookiejar
import json
import os
import stat
import sys
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from rooms import VERSION


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Web:
    def __init__(self, port: int):
        if not 1 <= port <= 65535:
            raise ValueError("invalid loopback port")
        self.origin = f"http://127.0.0.1:{port}"
        self.browser = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), NoRedirect(), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def request(self, method, path, data=None, kind="application/json"):
        req = urllib.request.Request(self.origin + path, data, method=method,
                                     headers={"Content-Type": kind, "Origin": self.origin})
        with self.browser.open(req, timeout=15) as result:
            return json.loads(result.read() or b"{}")

    def login(self, password: str) -> None:
        if not password:
            raise ValueError("empty Web password")
        self.request("POST", "/auth/session", json.dumps({"password": password}).encode())

    def rooms(self) -> dict | None:
        return next((g for g in self.request("GET", "/api/guests")["guests"] if g["id"] == "rooms"), None)

    def install(self, package: Path, *, replace: bool, socket: Path | None = None) -> None:
        if socket and (not socket.is_absolute() or socket.is_symlink() or not socket.is_socket()):
            raise ValueError("use an existing absolute Rooms socket path")
        with zipfile.ZipFile(package) as archive:
            manifest = json.loads(archive.read("package.json"))
            if (archive.testzip() or manifest["name"] != "openchamber-rooms" or manifest["version"] != VERSION
                    or manifest["openchamber"]["contributes"]["panel"]["id"] != "rooms"):
                raise ValueError("expected the matching Rooms plugin")
        if self.rooms() and not replace:
            raise ValueError("Rooms already installed; back up the previous plugin before using --replace")
        path = "/api/guests/upload" + ("?replace=true" if replace else "")
        result = self.request("POST", path, package.read_bytes(), "application/octet-stream")
        if result.get("guest", result)["id"] != "rooms":
            raise ValueError("unexpected extension id")
        self.request("PUT", "/api/guests/rooms/capabilities", b'{"granted":["service"]}')
        if socket:
            self.request("PUT", "/api/guests/rooms/service/sockets",
                         json.dumps({"id": "rooms", "path": str(socket)}).encode())
        app = self.rooms()
        if not app or app["version"] != VERSION or not app["enabled"] or not app["service"]["granted"]:
            raise ValueError("check the installed version, enablement and service permission in Web")
        if socket and not any(b["id"] == "rooms" and b["resolved"] == str(socket)
                              for b in app["service"]["socketBindings"]):
            raise ValueError("Web did not select the specified Rooms socket")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--password-file", type=Path, required=True)
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--socket", type=Path, help="override this extension's socket in Web")
    parser.add_argument("archive", type=Path)
    args = parser.parse_args()
    try:
        info = args.password_file.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.geteuid():
            raise ValueError("use a private password file owned by the caller")
        web = Web(args.port)
        web.login(args.password_file.read_text().rstrip("\r\n"))
        web.install(args.archive, replace=args.replace, socket=args.socket)
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as error:
        parser.error(str(error))
    print(f"Rooms {VERSION} enabled on {web.origin}; verify the account and socket in Web.")


if __name__ == "__main__":
    main()
