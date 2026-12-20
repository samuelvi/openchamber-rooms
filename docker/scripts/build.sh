#!/usr/bin/env bash
set -euo pipefail

# Work on a private copy so any host UID can run the image.
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cp -R /opt/rooms/. "$work/"
cd "$work"
python3 -m unittest discover -s tests -v
extension/node_modules/.bin/tsc --project extension/tsconfig.json
python3 scripts/build.py
node --check extension/panel/main.js
node --check extension/service/main.js
(
  cd extension
  bunx --no-install openchamber-guest-check
)
python3 - <<'PY'
import hashlib
import json
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

with zipfile.ZipFile("dist/rooms-web.zip") as archive:
    assert archive.testzip() is None
    assert archive.read("panel/main.js") == Path("extension/panel/main.js").read_bytes()
    assert b'<html lang="en">' in archive.read("panel/index.html")
    manifest = json.loads(archive.read("package.json"))
    assert manifest["openchamber"]["contributes"]["actions"][0]["label"] == "Share in Rooms"
with tarfile.open("dist/rooms-server.tar.gz") as archive:
    assert "docs/administration.md" in archive.getnames()
    config = json.load(archive.extractfile("config.example.json"))
    assert config["owner"] == "room1"
    assert config["members"] == ["user1", "user2"]
    with tempfile.TemporaryDirectory() as install:
        archive.extractall(install, filter="data")
        subprocess.run(["./roomsctl", "--help"], cwd=install, stdout=subprocess.DEVNULL, check=True)
        assert not any(Path(path).is_absolute() for path in [
            config["socket_path"], config["database_path"], config["opencode_password_file"],
            *config["projects"].values(),
        ])
for line in Path("dist/SHA256SUMS").read_text().splitlines():
    digest, name = line.split("  ", 1)
    assert hashlib.sha256((Path("dist") / name).read_bytes()).hexdigest() == digest
print("Archive contents, English UI, example accounts, and checksums verified.")
PY

# Export only after every check passes. Bind-mount the checkout at /output.
mkdir -p /output/dist /output/extension/panel
cp extension/panel/main.js /output/extension/panel/main.js
cp dist/rooms-web.zip dist/rooms-server.tar.gz dist/SHA256SUMS /output/dist/
