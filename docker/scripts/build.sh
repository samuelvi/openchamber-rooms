#!/usr/bin/env bash
set -euo pipefail

# Work on a private copy so any host UID can run the image.
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cp -R /opt/rooms/. "$work/"
cd "$work"
python3 -m unittest discover -s tests -v
extension/node_modules/.bin/tsc --project extension/tsconfig.json
ROOMS_OUTPUT_DIR="$work" python3 scripts/build.py
node --check extension/panel/main.js
node --check extension/service/main.js
(
  cd extension
  bunx --no-install openchamber-guest-check
)
python3 - <<'PY'
import hashlib
import json
import os
import re
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

with zipfile.ZipFile("rooms-web.zip") as archive:
    assert archive.testzip() is None
    assert archive.read("panel/main.js") == Path("extension/panel/main.js").read_bytes()
    assert b'<html lang="en">' in archive.read("panel/index.html")
    manifest = json.loads(archive.read("package.json"))
    assert manifest == json.loads(Path("extension/package.json").read_text())
    version = os.environ.get("ROOMS_RELEASE_VERSION")
    if version and manifest["version"] != version:
        raise SystemExit(f"Release tag {version} does not match Rooms {manifest['version']}")
    assert manifest["openchamber"]["contributes"]["actions"][0]["label"] == "Share in Rooms"
with tarfile.open("rooms-server.tar.gz") as archive:
    assert "docs/administration.md" in archive.getnames()
    assert archive.getmember("deploy/openchamber-rooms.service").isfile()
    assert archive.getmember("deploy/project-bridge.mjs").isfile()
    assert archive.getmember("deploy/install-web.mjs").isfile()
    assert archive.getmember("deploy/install_plugin.py").isfile()
    assert archive.getmember("deploy/stage_server.py").isfile()
    assert archive.getmember("contracts/v1.json").isfile()
    assert archive.getmember("SECURITY.md").isfile()
    assert archive.getmember("docs/access.md").isfile()
    assert archive.getmember("deploy/web-projects.mjs").isfile()
    assert archive.getmember("deploy/openchamber-rooms.initd").mode & 0o111
    config = json.load(archive.extractfile("config.example.json"))
    assert config["owner"] == "room1"
    assert config["member_groups"] == ["room-members"] and not config["members"]
    assert config["access_requests"] == {"enabled": True, "expiration_days": 7}
    with tempfile.TemporaryDirectory() as install:
        archive.extractall(install, filter="data")
        # A link may be valid in the checkout but point to a file omitted from the release.
        root = Path(install).resolve()
        for guide in root.rglob("*.md"):
            for link in re.findall(r"\]\(([^)#]+)", guide.read_text()):
                if link.startswith(("https://", "http://", "mailto:")):
                    continue
                target = (guide.parent / link).resolve()
                assert target.is_relative_to(root) and target.exists(), (guide.name, link)
        for command in [["./roomsctl"], ["python3", "deploy/install_plugin.py"], ["python3", "deploy/stage_server.py"]]:
            subprocess.run([*command, "--help"], cwd=install, stdout=subprocess.DEVNULL, check=True)
        assert not any(Path(path).is_absolute() for path in [
            config["socket_path"], config["database_path"],
            *(entry[key] for entry in config["projects"].values()
              for key in ("directory", "specs", "opencode_password_file", "opencode_socket")),
        ])
assert sorted(Path("SHA256SUMS").read_text().splitlines()) == sorted(
    f"{hashlib.sha256(Path(name).read_bytes()).hexdigest()}  {name}"
    for name in ("rooms-server.tar.gz", "rooms-web.zip")
)
print("Archive contents, English UI, example accounts, and checksums verified.")
PY

# Export only after every check passes.
cp extension/panel/main.js /output/panel/main.js
cp rooms-web.zip rooms-server.tar.gz SHA256SUMS /output/packages/
