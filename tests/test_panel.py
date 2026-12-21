"""Exercise the compiled extension and the SDK against an isolated browser host."""

import shutil
import subprocess
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CHROME = shutil.which("google-chrome") or shutil.which("chromium")
if not CHROME and Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome").is_file():
    CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
ROOT = Path(__file__).resolve().parents[1]


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        files = {
            "/": ROOT / "tests/panel-host.html",
            "/panel/": ROOT / "extension/panel/index.html",
            "/panel/main.js": ROOT / "extension/panel/main.js",
        }
        if self.path not in files:
            return self.send_error(404)
        self.send_response(200)
        self.send_header("Content-Type", "text/javascript" if self.path.endswith(".js") else "text/html")
        self.end_headers()
        self.wfile.write(files[self.path].read_bytes())


class PanelTests(unittest.TestCase):
    def test_share_switch_and_send_with_sdk(self):
        if not CHROME:
            self.skipTest("requires Chrome or Chromium and a built panel")
        with tempfile.TemporaryDirectory() as profile, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as server:
            worker = threading.Thread(target=server.serve_forever)
            worker.start()
            try:
                page = subprocess.run([
                    CHROME, "--headless", "--no-first-run", "--disable-background-networking",
                    f"--user-data-dir={profile}", "--virtual-time-budget=4000", "--dump-dom",
                    f"http://127.0.0.1:{server.server_port}/",
                ], capture_output=True, timeout=20, text=True, check=True)
            finally:
                server.shutdown()
                worker.join()
        self.assertIn('data-test="passed"', page.stdout, page.stdout[:400])
