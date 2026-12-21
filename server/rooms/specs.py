import hashlib
import os
import stat
import tempfile
from pathlib import Path

from .config import DEFAULT_SPEC_SUFFIX
from .errors import RoomsError
from .limits import KIB, MAX_SPEC_BYTES
from .storage import Store


def _check_size(content: bytes) -> None:
    if len(content) > MAX_SPEC_BYTES:
        raise RoomsError("INVALID", f"spec is larger than {MAX_SPEC_BYTES // KIB} KiB")


class Specs:
    def __init__(self, roots: dict[str, Path], store: Store, suffix: str = DEFAULT_SPEC_SUFFIX):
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

    def path(self, project: str, relative: str) -> Path:
        root = self.root(project)
        name = Path(relative)
        if name.parent != Path(".") or name.suffix != self.suffix:
            raise RoomsError("INVALID", "only direct Markdown files are supported")
        candidate = root / name
        if candidate.is_symlink():
            raise RoomsError("FORBIDDEN", "symbolic links are not allowed")
        if not candidate.is_file():
            raise RoomsError("NOT_FOUND", "spec file not found")
        return candidate

    @staticmethod
    def _snapshot(path: Path) -> dict:
        # Text and version must describe the same inode, even across a concurrent rename.
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(fd).st_mode):
                    raise RoomsError("INVALID", "expected a regular file")
                content = stream.read(MAX_SPEC_BYTES + 1)
        except FileNotFoundError:
            raise RoomsError("NOT_FOUND", "spec file not found") from None
        _check_size(content)
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            raise RoomsError("INVALID", "spec is not UTF-8") from None
        return {"name": path.name, "text": text,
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
        return self._snapshot(self.path(project, relative))

    def save(self, project, relative, room_id, actor, token, generation, base_version, text):
        # All cooperating writers and membership changes share this lock.
        with self.store.lock:
            path = self.path(project, relative)
            lease = self.store.get_lease(project, path.name, room_id, actor, token)
            if lease["generation"] != generation or self._snapshot(path)["version"] != base_version:
                raise RoomsError("STALE_VERSION", "spec changed since it was opened")
            encoded = text.encode("utf-8")
            _check_size(encoded)
            self._replace(path, encoded)
            return self.read(project, path.name)

    @staticmethod
    def _replace(path: Path, content: bytes) -> None:
        fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(fd, path.stat().st_mode & 0o777)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, path)
        finally:
            Path(temporary).unlink(missing_ok=True)
