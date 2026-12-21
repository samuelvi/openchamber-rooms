import pwd
import socket
import struct
from dataclasses import dataclass

PEER_CREDENTIALS = struct.Struct("3i")


@dataclass(frozen=True)
class Identity:
    uid: int
    username: str


def peer_identity(connection: socket.socket) -> Identity:
    """Resolve the Linux peer UID. Refuses platforms without SO_PEERCRED."""
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        raise RuntimeError("SO_PEERCRED is unavailable; Linux is required")
    raw = connection.getsockopt(socket.SOL_SOCKET, option, PEER_CREDENTIALS.size)
    _pid, uid, _gid = PEER_CREDENTIALS.unpack(raw)
    return Identity(uid=uid, username=pwd.getpwuid(uid).pw_name)
