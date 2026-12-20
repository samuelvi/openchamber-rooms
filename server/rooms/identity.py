from __future__ import annotations

import os
import pwd
import socket
import struct
from dataclasses import dataclass


@dataclass(frozen=True)
class Identity:
    uid: int
    username: str


def peer_identity(connection: socket.socket) -> Identity:
    """Resolve the Linux peer UID. Refuses platforms without SO_PEERCRED."""
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        raise RuntimeError("SO_PEERCRED is unavailable; Linux is required")
    raw = connection.getsockopt(socket.SOL_SOCKET, option, struct.calcsize("3i"))
    pid, uid, _gid = struct.unpack("3i", raw)
    del pid
    return Identity(uid=uid, username=pwd.getpwuid(uid).pw_name)


def current_identity() -> Identity:
    uid = os.geteuid()
    return Identity(uid=uid, username=pwd.getpwuid(uid).pw_name)
