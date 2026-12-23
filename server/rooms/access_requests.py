"""Private requests for membership. A code only identifies where to send a request."""

import hashlib
import secrets
import time
import uuid

from .access import Access, required
from .errors import RoomsError
from .identity import Identity

LINK_PREFIX = "rooms:request#"
ATTEMPTS_PER_MINUTE = 10
MAX_REASON = 500
DAY = 86400


def digest(code: str) -> bytes:
    return hashlib.sha256(code.encode()).digest()


class AccessRequests:
    def __init__(self, access: Access):
        self.access = access
        self.store = access.store
        self.db = access.db
        self.ttl = access.config.expiration_days * DAY

    def dispatch(self, peer: Identity, op: str, data: dict):
        actor = peer.username
        with self.store.lock:
            owner = self.access.authorize(peer)
            if not owner and op not in {"accessRequests.create", "accessRequests.list", "accessRequests.cancel"}:
                raise RoomsError("FORBIDDEN", "configured owner required")
            with self.db:
                self.store.resolve_pending("expired", expired=True)
            if op == "accessRequests.list":
                return self._list(peer, owner)
            if not self.access.config.requests_enabled:
                raise RoomsError("FORBIDDEN", "access requests are disabled")
            if op in {"accessCodes.create", "accessCodes.revoke"}:
                return self._code(actor, op, data)
            if op == "accessRequests.create" and not owner:
                return self._create(peer, data)
            if op == "accessRequests.cancel" and not owner:
                return self._decide(actor, data, "cancelled")
            if op in {"accessRequests.approve", "accessRequests.reject"}:
                return self._decide(actor, data, "approved" if op == "accessRequests.approve" else "rejected")
            raise RoomsError("INVALID", "unknown access operation")

    def _code(self, actor: str, op: str, data: dict) -> dict:
        room_id = required(data, "roomId")
        self.store.require_active(room_id, actor)
        with self.db:
            self.db.execute("DELETE FROM room_access_codes WHERE room_id=?", (room_id,))
            self.store._audit(actor, op, room_id)
            if op == "accessCodes.revoke":
                return {"revoked": True}
            code = secrets.token_urlsafe(32)
            expires = time.time() + self.ttl
            self.db.execute("INSERT INTO room_access_codes VALUES(?,?,?)", (room_id, digest(code), expires))
            return {"code": code, "link": LINK_PREFIX + code, "expiresAt": expires}

    def _limit(self, actor: str) -> None:
        # Commit before validating the token so rejected attempts also count across restarts.
        now = time.time()
        with self.db:
            row = self.db.execute("SELECT since,attempts FROM access_attempts WHERE username=?", (actor,)).fetchone()
            if not row or now - row[0] >= 60:
                self.db.execute("INSERT OR REPLACE INTO access_attempts VALUES(?,?,1)", (actor, now))
            elif row[1] >= ATTEMPTS_PER_MINUTE:
                raise RoomsError("BUSY", "too many requests; try again in a minute")
            else:
                self.db.execute("UPDATE access_attempts SET attempts=attempts+1 WHERE username=?", (actor,))

    def _create(self, peer: Identity, data: dict) -> dict:
        actor = peer.username
        self._limit(actor)
        code = required(data, "code").strip().removeprefix(LINK_PREFIX)
        reason = data.get("reason", "")
        if not isinstance(reason, str) or len(reason) > MAX_REASON or (reason and not reason.isprintable()):
            raise RoomsError("INVALID", "reason must be at most 500 printable characters")
        now = time.time()
        room = self.db.execute("""
            SELECT r.id,r.revision FROM room_access_codes c JOIN rooms r ON r.id=c.room_id
            WHERE c.digest=? AND c.expires_at>? AND r.state='active'
        """, (digest(code), now)).fetchone()
        if not room:
            raise RoomsError("INVALID", "invalid or expired access code")
        room_id = room["id"]
        if self.db.execute("SELECT 1 FROM members WHERE room_id=? AND username=? AND active=1",
                           (room_id, actor)).fetchone():
            raise RoomsError("INVALID", "already a member")
        pending = self.db.execute("SELECT id FROM access_requests WHERE room_id=? AND username=? AND state='pending'",
                                  (room_id, actor)).fetchone()
        if pending:
            return {"id": pending[0], "state": "pending"}
        key = uuid.uuid4().hex
        with self.db:
            self.db.execute("INSERT INTO access_requests VALUES(?,?,?,?,?,?,'pending',?,?,NULL)",
                            (key, room_id, actor, peer.uid, reason.strip(), room["revision"], now, now + self.ttl))
            self.store._audit(actor, "access.pending", key)
            self.store.notify(self.access.owner.username, "access.pending", key)
        return {"id": key, "state": "pending"}

    def _list(self, peer: Identity, owner: bool) -> list[dict]:
        fields = "id,username,reason,state,created_at,expires_at,resolved_at"
        if owner:
            self.access.reconcile()
            rows = self.db.execute(f"SELECT {fields},room_id,revision FROM access_requests "
                                   "ORDER BY state='pending' DESC,created_at DESC LIMIT 100")
        else:
            rows = self.db.execute(f"SELECT {fields} FROM access_requests WHERE username=? AND uid=? "
                                   "ORDER BY state='pending' DESC,created_at DESC LIMIT 100",
                                   (peer.username, peer.uid))
        return [dict(row) for row in rows]

    def _decide(self, actor: str, data: dict, state: str) -> dict:
        key = required(data, "id")
        row = self.db.execute("SELECT * FROM access_requests WHERE id=? AND state='pending'", (key,)).fetchone()
        if not row or (state == "cancelled" and row["username"] != actor):
            raise RoomsError("NOT_FOUND", "pending request not found")
        if state == "approved":
            if self.access.member(row["username"]) != row["uid"]:
                raise RoomsError("FORBIDDEN", "applicant identity changed")
            room = self.store.check_revision(row["room_id"], actor, data.get("revision", 0))
            if room["revision"] != row["revision"] and data.get("confirmChanges") is not True:
                raise RoomsError("STALE_VERSION", "review and confirm the current room projects")
        with self.db:
            if state == "approved":
                self.store.grant(row["room_id"], actor, row["username"], "room.approve")
            self.store.resolve_pending(state, request=key, actor=actor)
        return {"id": key, "state": state}
