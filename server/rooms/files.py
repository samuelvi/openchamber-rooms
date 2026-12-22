"""Read-only, descriptor-relative access to the assigned project for the Web explorer."""
import os
import stat
from contextlib import contextmanager
from pathlib import Path

from .errors import RoomsError
from .limits import MAX_SPEC_BYTES


def visible_name(name: str) -> bool:
    return bool(name) and not name.startswith(".") and "\\" not in name and name.isprintable()


class ProjectFiles:
    def __init__(self, directories: dict[str, Path]):
        self.directories = directories.copy()
        self.roots = {key: root.stat() for key, root in directories.items()}

    @contextmanager
    def _open(self, project: str, relative: str):
        parts = relative.split("/") if relative else []
        if len(parts) > 64 or not all(visible_name(part) for part in parts):
            raise RoomsError("FORBIDDEN", "invalid project path")
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        root = self.roots[project]
        fd = os.open(self.directories[project], flags | os.O_DIRECTORY)
        try:
            if not os.path.samestat(root, os.fstat(fd)):
                raise RoomsError("OFFLINE", "project directory changed")
            for index, part in enumerate(parts):
                child = os.open(part, flags if index == len(parts) - 1 else flags | os.O_DIRECTORY, dir_fd=fd)
                os.close(fd)
                fd = child
                if os.fstat(fd).st_dev != root.st_dev:
                    raise RoomsError("FORBIDDEN", "nested mounts are unavailable")
            yield fd
        finally:
            os.close(fd)

    @staticmethod
    def _entry(info: os.stat_result) -> dict:
        if stat.S_ISDIR(info.st_mode):
            return {"isDirectory": True, "isFile": False}
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise RoomsError("FORBIDDEN", "unsupported file")
        return {"isDirectory": False, "isFile": True, "size": info.st_size, "mtimeMs": int(info.st_mtime * 1000)}

    def request(self, op: str, project: str, relative: str):
        if project not in self.roots or not isinstance(relative, str):
            raise RoomsError("INVALID", "project directory and relative path required")
        try:
            with self._open(project, relative) as fd:
                entry = self._entry(os.fstat(fd))
                if op == "files.stat":
                    return entry
                if op == "files.list" and entry["isDirectory"]:
                    entries = []
                    for name in sorted(os.listdir(fd)):
                        if not visible_name(name):
                            continue
                        try:
                            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                            if info.st_dev == self.roots[project].st_dev:
                                entries.append({"name": name, **self._entry(info)})
                        except (FileNotFoundError, RoomsError):
                            continue
                    return entries
                if op == "files.read" and entry["isFile"]:
                    with os.fdopen(fd, "rb", closefd=False) as stream:
                        content = stream.read(MAX_SPEC_BYTES + 1)
                    if len(content) > MAX_SPEC_BYTES or b"\0" in content:
                        raise RoomsError("INVALID", "expected a small text file")
                    return content.decode("utf-8")
        except (OSError, UnicodeError):
            raise RoomsError("NOT_FOUND", "project entry unavailable") from None
        raise RoomsError("INVALID", "unsupported project file operation")
