from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from pathlib import Path

from .errors import RoomsError
from .storage import Store

MAX_SPEC = 256 * 1024


class Specs:
    def __init__(self, roots: dict[str, Path], store: Store, suffix=".md"):
        self.roots = roots
        self.store = store
        self.suffix = suffix

    def root(self, project: str) -> Path:
        try:
            root = self.roots[project]
        except KeyError:
            raise RoomsError("NOT_FOUND", "project not found") from None
        root = root.resolve()
        if not root.is_dir():
            raise RoomsError("OFFLINE", "project root is unavailable")
        return root

    def path(self, project: str, relative: str) -> tuple[Path, str]:
        root = self.root(project)
        name = Path(relative)
        if name.parent != Path(".") or name.suffix != self.suffix:
            raise RoomsError("INVALID", "only direct Markdown files are supported")
        candidate = root / name
        if candidate.is_symlink():
            raise RoomsError("FORBIDDEN", "symbolic links are not allowed")
        if not candidate.is_file():
            raise RoomsError("NOT_FOUND", "spec file not found")
        return candidate, candidate.name

    @staticmethod
    def _snapshot(path: Path) -> dict:
        # Text and version must describe the same inode, even across a concurrent rename.
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise RoomsError("INVALID", "expected a regular file")
                content = stream.read(MAX_SPEC + 1)
        except FileNotFoundError:
            raise RoomsError("NOT_FOUND", "spec file not found") from None
        if len(content) > MAX_SPEC:
            raise RoomsError("INVALID", "spec is larger than 256 KiB")
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            raise RoomsError("INVALID", "spec is not UTF-8") from None
        return {"id": path.name, "name": path.name, "text": text,
                "version": hashlib.sha256(content).hexdigest(), "size": len(content)}

    def list(self, project: str) -> list[dict]:
        specs = []
        for path in sorted(self.root(project).iterdir()):
            if path.suffix != self.suffix or path.is_symlink() or not path.is_file():
                continue
            try:
                spec = self._snapshot(path)
            except RoomsError as error:
                if error.code not in {"INVALID", "NOT_FOUND"}:
                    raise
                continue
            del spec["text"]
            specs.append(spec)
        return specs

    def read(self, project: str, relative: str) -> dict:
        path, _ = self.path(project, relative)
        return self._snapshot(path)

    def save(self, project, relative, room_id, actor, token, generation, base_version, text):
        # All cooperating writers and membership changes share this lock.
        with self.store.lock:
            return self._save(project, relative, room_id, actor, token, generation, base_version, text)

    def _save(self, project, relative, room_id, actor, token, generation, base_version, text):
        path, name = self.path(project, relative)
        lease = self.store.get_lease(project, name, room_id, actor, token)
        if lease["generation"] != generation or self._snapshot(path)["version"] != base_version:
            raise RoomsError("STALE_VERSION", "spec changed since it was opened")
        encoded = text.encode("utf-8")
        if len(encoded) > MAX_SPEC:
            raise RoomsError("INVALID", "spec is larger than 256 KiB")
        directory = path.parent
        fd, temporary = tempfile.mkstemp(prefix=f".{name}.", dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(fd, path.stat().st_mode & 0o777)
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return self.read(project, name)
