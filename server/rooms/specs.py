from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from .errors import RoomsError
from .storage import Store


class Specs:
    def __init__(self, roots: dict[str, Path], store: Store, suffix=".md"):
        self.roots = roots
        self.store = store
        self.suffix = suffix

    def root(self, project: str) -> Path:
        try:
            root = self.roots[project]
        except KeyError:
            raise RoomsError("NOT_FOUND", "project not found")
        root = root.resolve()
        if not root.is_dir():
            raise RoomsError("OFFLINE", "project root is unavailable")
        return root

    def path(self, project: str, relative: str) -> tuple[Path, str]:
        root = self.root(project)
        raw_candidate = root / relative
        if raw_candidate.is_symlink():
            raise RoomsError("FORBIDDEN", "symbolic links are not allowed")
        candidate = raw_candidate.resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            raise RoomsError("FORBIDDEN", "path escapes project root")
        if candidate.parent != root or candidate.suffix != self.suffix:
            raise RoomsError("INVALID", "only direct .md files are supported")
        if candidate.is_symlink() or not candidate.is_file():
            raise RoomsError("NOT_FOUND", "spec file not found")
        return candidate, candidate.name

    @staticmethod
    def version(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def list(self, project: str) -> list[dict]:
        root = self.root(project)
        return [
            {"id": p.name, "name": p.name, "version": self.version(p),
             "size": p.stat().st_size}
            for p in sorted(root.iterdir()) if p.is_file() and p.suffix == self.suffix
        ]

    def read(self, project: str, relative: str) -> dict:
        path, name = self.path(project, relative)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise RoomsError("INVALID", "spec is not UTF-8")
        if len(path.read_bytes()) > 256 * 1024:
            raise RoomsError("INVALID", "spec is larger than 256 KiB")
        return {"id": name, "name": name, "text": text, "version": self.version(path)}

    def save(self, project, relative, room_id, actor, token, generation, base_version, text):
        path, name = self.path(project, relative)
        lease = self.store.get_lease(project, name, room_id, actor, token)
        if int(lease["generation"]) != int(generation) or self.version(path) != base_version:
            raise RoomsError("STALE_VERSION", "spec changed since it was opened")
        encoded = text.encode("utf-8")
        if len(encoded) > 256 * 1024:
            raise RoomsError("INVALID", "spec is larger than 256 KiB")
        directory = path.parent
        fd, temporary = tempfile.mkstemp(prefix=f".{name}.", dir=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return self.read(project, name)
