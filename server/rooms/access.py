"""Authorization of Unix peers and administration of installation-wide access."""

import logging
import sqlite3
import threading
import time

from . import VERSION, identity
from .config import Config
from .errors import RoomsError
from .identity import Identity
from .limits import valid_field
from .storage import Store

MAX_INVITEES = 50
ACTIVITY_LIMIT = 100
RECONCILE_SECONDS = 30
logger = logging.getLogger(__name__)


def required(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not valid_field(value):
        raise RoomsError("INVALID", f"invalid or missing {key}")
    return value


class Access:
    def __init__(self, config: Config, store: Store, owner: Identity):
        self.config = config
        self.owner = owner
        self.store = store
        self.db = store.db
        self.reconcile()
        if not config.requests_enabled:
            with self.db:
                self.db.execute("DELETE FROM room_access_codes")
                store.resolve_pending("invalidated")

    def reconcile(self) -> None:
        """Also retire grants whose former holders can no longer reach the socket."""
        with self.store.lock:
            rows = self.db.execute("""
                SELECT username FROM members WHERE role='member' AND active=1
                UNION SELECT username FROM access_requests WHERE state='pending'
            """).fetchall()
            for row in rows:
                self._refresh(row[0])

    def monitor(self, stop: threading.Event) -> None:
        """Check outstanding grants even when all browsers are closed."""
        while not stop.wait(RECONCILE_SECONDS):
            try:
                with self.store.lock:
                    with self.db:
                        self.store.resolve_pending("expired")
                    self.reconcile()
            except (OSError, sqlite3.Error):
                logger.exception("Could not refresh account eligibility; retrying on the next check")

    def _refresh(self, name: str) -> int | None:
        uid = identity.member_uid(self.config, name)
        row = self.db.execute("SELECT uid,suspended FROM accounts WHERE username=?", (name,)).fetchone()
        if row and row["uid"] == uid:
            return None if row["suspended"] else uid
        with self.db:
            if uid is None or row:
                self.store.invalidate_user(name, "system", "room.ineligible")
                self.db.execute("DELETE FROM notifications WHERE username=?", (name,))
            if uid is None:
                return None
            self.db.execute("INSERT INTO accounts(username,uid) VALUES(?,?) "
                            "ON CONFLICT(username) DO UPDATE SET uid=excluded.uid", (name, uid))
            return None if row and row["suspended"] else uid

    def member(self, name: str) -> int:
        with self.store.lock:
            uid = self._refresh(name)
            if uid is None:
                raise RoomsError("FORBIDDEN", "account is not eligible or is suspended")
            return uid

    def authorize(self, peer: Identity) -> bool:
        if peer.username == self.owner.username:
            try:
                if peer == self.owner and identity.lookup(peer.username).pw_uid == peer.uid:
                    return True
            except KeyError:
                pass
            raise RoomsError("FORBIDDEN", "owner identity changed")
        if self.member(peer.username) != peer.uid:
            raise RoomsError("FORBIDDEN", "member identity changed")
        return False

    def describe(self, actor: str, owner: bool) -> dict:
        # A visible panel refreshes this badge regularly. Avoid fetching histories.
        with self.store.lock:
            query = "SELECT COUNT(*) FROM access_requests WHERE state='pending' AND expires_at>?"
            params = (time.time(),) if owner else (time.time(), actor)
            pending = self.db.execute(query if owner else query + " AND username=?", params).fetchone()[0]
        return {"username": actor, "role": "owner" if owner else "member", "version": VERSION,
                "pendingRequests": pending,
                "capabilities": {"manage": owner, "accessRequests": self.config.requests_enabled,
                                 "collaboration": bool(self.config.agents)}}

    def invite(self, data: dict) -> dict:
        room_id = required(data, "roomId")
        names = data.get("usernames", [data.get("username")])
        if not isinstance(names, list) or not 1 <= len(names) <= MAX_INVITEES or not all(
                isinstance(n, str) and valid_field(n) for n in names):
            raise RoomsError("INVALID", f"choose 1–{MAX_INVITEES} usernames")
        unique = dict.fromkeys(names)
        owner = self.owner.username
        with self.store.lock:
            for name in unique:
                self.member(name)
            if "revision" in data:
                self.store.check_revision(room_id, owner, data["revision"])
            with self.db:
                for name in unique:
                    self.store.grant(room_id, owner, name, "room.invite")
                    self.store.resolve_pending("invalidated", room=room_id, username=name, actor=owner)
            return self.store.room(room_id, owner)

    def users(self, op: str, data: dict):
        with self.store.lock:
            if op == "users.list":
                self.reconcile()
                blocked = {row[0] for row in self.db.execute("SELECT username FROM accounts WHERE suspended=1")}
                return [{"username": name, "suspended": name in blocked}
                        for name in sorted(identity.candidates(self.config) | blocked)]
            username = required(data, "username")
            if username == self.owner.username:
                raise RoomsError("FORBIDDEN", "owner access cannot be changed here")
            eligible = self._refresh(username)
            row = self.db.execute("SELECT suspended FROM accounts WHERE username=?", (username,)).fetchone()
            suspended = bool(row and row[0])
            if not suspended and eligible is None:
                raise RoomsError("FORBIDDEN", "unknown account")
            if op == "users.get":
                return {"username": username, "suspended": suspended,
                        "rooms": [room["id"] for room in self.store.list_rooms(username)],
                        "projects": sorted(self.store.assigned_projects(username))}
            if op not in {"users.suspend", "users.reactivate"}:
                raise RoomsError("INVALID", "unknown user operation")
            suspend = op == "users.suspend"
            if suspend != suspended:
                with self.db:
                    self.db.execute("UPDATE accounts SET suspended=? WHERE username=?", (suspend, username))
                    if suspend:
                        self.store.invalidate_user(username, self.owner.username, "room.suspended")
                    self.store.audit(self.owner.username, op, username)
            return {"username": username, "suspended": suspend}

    def activity(self, actor: str, op: str, data: dict):
        with self.store.lock:
            if op == "audit.list":
                return [dict(row) for row in self.db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT ?",
                                                            (ACTIVITY_LIMIT,))]
            if op == "notifications.list":
                return [dict(row) for row in self.db.execute(
                    "SELECT id,event,target,created_at,seen FROM notifications WHERE username=? "
                    "ORDER BY seen,id DESC LIMIT ?", (actor, ACTIVITY_LIMIT))]
            if op == "notifications.read":
                number = data.get("id")
                if type(number) is not int or not 0 < number < 2**63:
                    raise RoomsError("INVALID", "invalid notification id")
                with self.db:
                    self.db.execute("UPDATE notifications SET seen=1 WHERE username=? AND id=?", (actor, number))
                return {"read": True}
            raise RoomsError("INVALID", "unknown activity operation")
