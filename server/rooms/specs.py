import hashlib
import os
import secrets
import stat
from contextlib import contextmanager, suppress
from pathlib import Path

from .config import DEFAULT_SPEC_SUFFIX
from .errors import RoomsError
from .files import visible_name
from .limits import KIB, MAX_SPEC_BYTES
from .storage import Store


def _check_size(content: bytes) -> None:
    if len(content) > MAX_SPEC_BYTES:
        raise RoomsError("INVALID", f"spec is larger than {MAX_SPEC_BYTES // KIB} KiB")


class Specs:
    def __init__(self, roots: dict[str, Path], store: Store, suffix: str = DEFAULT_SPEC_SUFFIX):
        # Config already resolved these paths. Never follow a replacement link at startup.
        self.roots = roots.copy()
        self.identities = {key: root.stat() for key, root in self.roots.items()}
        self.store = store
        self.suffix = suffix

    def root(self, project: str) -> Path:
        try:
            root = self.roots[project]
        except KeyError:
            raise RoomsError("NOT_FOUND", "project not found") from None
        if root.resolve() != root or not root.is_dir() or not os.path.samestat(root.stat(), self.identities[project]):
            raise RoomsError("OFFLINE", "project root is unavailable or changed")
        return root

    @contextmanager
    def _directory(self, project: str):
        # Pin the configured directory through the entire operation, including the final rename.
        fd = os.open(self.root(project), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not os.path.samestat(os.fstat(fd), self.identities[project]):
                raise RoomsError("FORBIDDEN", "project root changed")
            yield fd
        finally:
            os.close(fd)

    def path(self, project: str, relative: str) -> Path:
        root = self.root(project)
        name = Path(relative)
        if name.parent != Path(".") or not visible_name(name.name) or name.suffix != self.suffix:
            raise RoomsError("INVALID", "only direct Markdown files are supported")
        candidate = root / name
        if candidate.is_symlink():
            raise RoomsError("FORBIDDEN", "symbolic links are not allowed")
        if not candidate.is_file():
            raise RoomsError("NOT_FOUND", "spec file not found")
        return candidate

    @staticmethod
    def _snapshot(directory: int, name: str) -> dict:
        # Text and version must describe the same inode, even across a concurrent rename.
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise RoomsError("INVALID", "expected a regular file with a single link")
                content = stream.read(MAX_SPEC_BYTES + 1)
        except FileNotFoundError:
            raise RoomsError("NOT_FOUND", "spec file not found") from None
        _check_size(content)
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            raise RoomsError("INVALID", "spec is not UTF-8") from None
        return {"name": name, "text": text,
                "version": hashlib.sha256(content).hexdigest(), "size": len(content)}

    def list(self, project: str) -> list[dict]:
        specs = []
        with self._directory(project) as directory:
            for name in sorted(os.listdir(directory)):
                if not visible_name(name) or Path(name).suffix != self.suffix:
                    continue
                try:
                    info = os.stat(name, dir_fd=directory, follow_symlinks=False)
                    if not stat.S_ISREG(info.st_mode):
                        continue
                    spec = self._snapshot(directory, name)
                except FileNotFoundError:
                    continue
                except RoomsError as error:
                    if error.code not in {"INVALID", "NOT_FOUND"}:
                        raise
                    continue
                del spec["text"]
                specs.append(spec)
        return specs

    def read(self, project: str, relative: str) -> dict:
        with self._directory(project) as directory:
            return self._snapshot(directory, self.path(project, relative).name)

    def save(self, project, relative, room_id, actor, token, generation, base_version, text):
        # All cooperating writers and membership changes share this lock.
        with self.store.lock, self._directory(project) as directory:
            path = self.path(project, relative)
            lease = self.store.get_lease(project, path.name, room_id, actor, token)
            if lease["generation"] != generation or self._snapshot(directory, path.name)["version"] != base_version:
                raise RoomsError("STALE_VERSION", "spec changed since it was opened")
            encoded = text.encode("utf-8")
            _check_size(encoded)
            self._replace(directory, path.name, encoded)
            return self._snapshot(directory, path.name)

    @staticmethod
    def _replace(directory: int, name: str, content: bytes) -> None:
        temporary = ".rooms-" + secrets.token_hex(16)
        fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                os.fchmod(fd, os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode & 0o777)
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, name, src_dir_fd=directory, dst_dir_fd=directory)
        finally:
            with suppress(FileNotFoundError):
                os.unlink(temporary, dir_fd=directory)
