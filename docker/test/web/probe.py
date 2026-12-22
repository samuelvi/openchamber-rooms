"""Executed by OpenCode in the disposable worker, never by the Web controller."""
import subprocess
import sys
from pathlib import Path


def main():
    root = Path.cwd()
    if root not in (Path("/home/room1/A"), Path("/home/room1/B")):
        raise RuntimeError("expected a demo project working directory")
    other = root.with_name("B" if root.name == "A" else "A")
    if Path(f"/run/agent-{other.name}").exists() or Path("/run/openchamber-rooms/rooms.sock").exists():
        raise RuntimeError("unexpected foreign API mount")
    if (root / "marker").read_text() != root.name:
        raise RuntimeError("wrong project marker")
    output = subprocess.check_output([sys.executable, root / "action.py"], text=True)
    if output.strip() != f"Executed {root.name}":
        raise RuntimeError("wrong project action")
    proof = root / "specs" / "proof.md"
    proof.write_text(output)
    if proof.read_text() != output:
        raise RuntimeError("write check failed")
    # Open for writing without truncation. Never change the other marker, even on failure.
    for mode in ("r", "r+"):
        try:
            with (other / "marker").open(mode):
                raise RuntimeError("unexpected cross-project access")
        except (FileNotFoundError, PermissionError):
            pass
    result = subprocess.run([sys.executable, other / "action.py"], capture_output=True, check=False)
    if result.returncode == 0 or other.exists():
        raise RuntimeError("unexpected foreign project mount")
    print(f"{root.name} OK / {other.name} BLOCKED")


if __name__ == "__main__":
    main()
