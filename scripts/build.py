import hashlib
import os
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    subprocess.run(
        ["bunx", "--no-install", "openchamber-guest-bundle", "panel/main.ts", "panel/main.js"],
        cwd=ROOT / "extension",
        check=True,
    )
    output = Path(os.environ.get("ROOMS_OUTPUT_DIR") or tempfile.mkdtemp(prefix="rooms-"))
    output.mkdir(parents=True, exist_ok=True)
    extension_zip = output / "rooms-web.zip"
    with zipfile.ZipFile(extension_zip, "w", zipfile.ZIP_DEFLATED) as archive:
        for relative in ["package.json", "panel/index.html", "panel/main.js", "service/main.js"]:
            path = ROOT / "extension" / relative
            archive.write(path, relative)
    server_tar = output / "rooms-server.tar.gz"
    with tarfile.open(server_tar, "w:gz") as archive:
        for relative in ["roomsctl", "server", "config.example.json", "contracts/v1.json", "SECURITY.md",
                         "docs/administration.md", "docs/access.md", "docs/validation.md", "deploy"]:
            path = ROOT / relative
            archive.add(path, arcname=relative, filter=lambda info: (
                None if "__pycache__" in Path(info.name).parts or info.name.endswith(".pyc") else info
            ))
    checksums = []
    for path in (server_tar, extension_zip):
        checksums.append(f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}")
    (output / "SHA256SUMS").write_text("\n".join(checksums) + "\n")
    print(f"built {extension_zip} and {server_tar}")


if __name__ == "__main__":
    main()
