import grp
import os
import pwd
import socket
import struct
from dataclasses import dataclass

from .config import Config

PEER_CREDENTIALS = struct.Struct("3i")
MIN_GROUP_UID = 1000


@dataclass(frozen=True)
class Identity:
    uid: int
    username: str


def lookup(name: str) -> pwd.struct_passwd:
    record = pwd.getpwnam(name)
    if pwd.getpwuid(record.pw_uid).pw_name != name:
        raise KeyError(name)
    return record


def member_uid(config: Config, name: str) -> int | None:
    """Resolve current NSS membership, including the primary group, on every decision."""
    if name == config.owner:
        return None
    try:
        user = lookup(name)
        if name in config.members:
            return user.pw_uid
        if not config.member_groups or user.pw_uid < MIN_GROUP_UID or user.pw_uid == 65534:
            return None
        gids = os.getgrouplist(name, user.pw_gid)
    except KeyError:
        return None
    for group in config.member_groups:
        try:
            if grp.getgrnam(group).gr_gid in gids:
                return user.pw_uid
        except KeyError:
            # A removed group cannot invalidate an independent, still valid grant.
            continue
    return None


def candidates(config: Config) -> set[str]:
    names = set(config.members)
    if config.member_groups:
        names.update(record.pw_name for record in pwd.getpwall())
    return {name for name in names if member_uid(config, name) is not None}


def peer_identity(connection: socket.socket) -> Identity:
    """Resolve the Linux peer UID. Refuses platforms without SO_PEERCRED."""
    option = getattr(socket, "SO_PEERCRED", None)
    if option is None:
        raise RuntimeError("SO_PEERCRED is unavailable; Linux is required")
    raw = connection.getsockopt(socket.SOL_SOCKET, option, PEER_CREDENTIALS.size)
    _pid, uid, _gid = PEER_CREDENTIALS.unpack(raw)
    return Identity(uid=uid, username=pwd.getpwuid(uid).pw_name)
