from __future__ import annotations

import json
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def main():
    subprocess.run(
        ["bunx", "openchamber-guest-bundle", "panel/main.ts", "panel/main.js"],
        cwd=ROOT / "extension",
        check=True,
    )
    if DIST.exists():
        shutil.rmtree(DIST)
    DIST.mkdir()
    extension_zip = DIST / "rooms-web.zip"
    with zipfile.ZipFile(extension_zip, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative in ["package.json", "panel/index.html", "panel/main.js", "service/main.js"]:
            path = ROOT / "extension" / relative
            archive.write(path, relative)
    server_tar = DIST / "rooms-server.tar.gz"
    with tarfile.open(server_tar, "w:gz") as archive:
        for relative in ["roomsctl", "server", "config.example.json", "docs/administration.md", "deploy"]:
            path = ROOT / relative
            archive.add(path, arcname=relative, filter=lambda info: (
                None if "/__pycache__/" in f"/{info.name}" or info.name.endswith(".pyc") else info
            ))
    checksums = []
    for path in sorted(DIST.iterdir()):
        checksums.append(f"{__import__('hashlib').sha256(path.read_bytes()).hexdigest()}  {path.name}")
    (DIST / "SHA256SUMS").write_text("\n".join(checksums) + "\n")
    print(f"built {extension_zip} and {server_tar}")


if __name__ == "__main__":
    main()
