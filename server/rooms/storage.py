from __future__ import annotations

import fcntl
import sqlite3
import threading
import time
import uuid
from functools import wraps
from pathlib import Path

from .errors import RoomsError

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS rooms (
  id TEXT PRIMARY KEY, project_id TEXT NOT NULL, session_id TEXT NOT NULL UNIQUE,
  owner TEXT NOT NULL, state TEXT NOT NULL, created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
  room_id TEXT NOT NULL, username TEXT NOT NULL, role TEXT NOT NULL,
  active INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL,
  PRIMARY KEY(room_id, username), FOREIGN KEY(room_id) REFERENCES rooms(id)
);
CREATE TABLE IF NOT EXISTS submissions (
  room_id TEXT NOT NULL, nonce TEXT NOT NULL, actor TEXT NOT NULL,
  message_id TEXT NOT NULL, text TEXT NOT NULL, state TEXT NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL,
  PRIMARY KEY(room_id, nonce), FOREIGN KEY(room_id) REFERENCES rooms(id)
);
CREATE TABLE IF NOT EXISTS leases (
  project_id TEXT NOT NULL, path TEXT NOT NULL, room_id TEXT NOT NULL,
  username TEXT NOT NULL, token TEXT NOT NULL, generation INTEGER NOT NULL,
  expires_at REAL NOT NULL, PRIMARY KEY(project_id, path)
);
CREATE INDEX IF NOT EXISTS recent_author_submissions ON submissions(room_id, actor, created_at DESC);
CREATE INDEX IF NOT EXISTS active_members ON members(username, room_id) WHERE active=1;
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL,
  action TEXT NOT NULL, target TEXT NOT NULL, result TEXT NOT NULL,
  created_at REAL NOT NULL
);
"""


def locked(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return wrapped


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.process_lock = path.with_suffix(path.suffix + ".lock").open("a")
        try:
            fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.process_lock.close()
            raise RoomsError("BUSY", "another Rooms process owns this database") from None
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        # A previous process may have stopped after upstream acceptance.
        self.db.execute("UPDATE submissions SET state='uncertain' WHERE state='dispatching'")
        self.db.commit()

    def close(self) -> None:
        self.db.close()
        self.process_lock.close()

    def _audit(self, actor: str, action: str, target: str, result: str = "ok"):
        self.db.execute(
            "INSERT INTO audit(actor, action, target, result, created_at) VALUES(?,?,?,?,?)",
            (actor, action, target, result, time.time()),
        )

    def create_room(self, project_id: str, session_id: str, owner: str) -> dict:
        room_id = "room_" + uuid.uuid4().hex
        with self.lock, self.db:
            existing = self.db.execute(
                "SELECT id, project_id, state FROM rooms WHERE session_id=?", (session_id,)
            ).fetchone()
            if existing:
                if existing["project_id"] != project_id:
                    raise RoomsError("INVALID", "session already belongs to another project")
                if existing["state"] != "active":
                    raise RoomsError("INVALID", "room is closed; reopen it explicitly")
                return self.room(existing["id"], owner)
            self.db.execute(
                "INSERT INTO rooms VALUES(?,?,?,?,?,?)",
                (room_id, project_id, session_id, owner, "active", time.time()),
            )
            self.db.execute(
                "INSERT INTO members VALUES(?,?,?,?,?)",
                (room_id, owner, "owner", 1, time.time()),
            )
            self._audit(owner, "room.share", room_id)
        return self.room(room_id, owner)

    @staticmethod
    def _room(row: sqlite3.Row, role: str, members: list[dict]) -> dict:
        return {
            "id": row["id"], "projectId": row["project_id"],
            "sessionId": row["session_id"], "state": row["state"],
            "role": role, "members": members,
        }

    @locked
    def room(self, room_id: str, actor: str) -> dict:
        row = self.db.execute("SELECT * FROM rooms WHERE id=?", (room_id,)).fetchone()
        if not row:
            raise RoomsError("NOT_FOUND", "room not found")
        member = self.db.execute(
            "SELECT role, active FROM members WHERE room_id=? AND username=?",
            (room_id, actor),
        ).fetchone()
        if not member or not member["active"]:
            raise RoomsError("FORBIDDEN", "not a room member")
        members = self.db.execute(
            "SELECT username, role FROM members WHERE room_id=? AND active=1",
            (room_id,),
        ).fetchall()
        return self._room(row, member["role"], [dict(m) for m in members])

    @locked
    def list_rooms(self, actor: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT r.*, viewer.role AS viewer_role, m.username, m.role FROM rooms r "
            "JOIN members viewer ON viewer.room_id=r.id AND viewer.username=? AND viewer.active=1 "
            "JOIN members m ON m.room_id=r.id AND m.active=1 "
            "ORDER BY r.created_at DESC, r.id, m.username", (actor,)
        )
        rooms = {}
        for row in rows:
            if row["id"] not in rooms:
                rooms[row["id"]] = self._room(row, row["viewer_role"], [])
            rooms[row["id"]]["members"].append({"username": row["username"], "role": row["role"]})
        return list(rooms.values())

    def require_owner(self, room_id: str, actor: str) -> dict:
        room = self.room(room_id, actor)
        if room["role"] != "owner":
            raise RoomsError("FORBIDDEN", "owner role required")
        return room

    def require_active(self, room_id: str, actor: str) -> dict:
        room = self.room(room_id, actor)
        if room["state"] != "active":
            raise RoomsError("INVALID", "room is closed")
        return room

    @locked
    def add_member(self, room_id: str, actor: str, username: str) -> dict:
        if self.require_owner(room_id, actor)["state"] != "active":
            raise RoomsError("INVALID", "room is closed")
        with self.db:
            self.db.execute(
                "INSERT INTO members VALUES(?,?,?,?,?) "
                "ON CONFLICT(room_id, username) DO UPDATE SET active=1",
                (room_id, username, "member", 1, time.time()),
            )
            self._audit(actor, "room.invite", f"{room_id}:{username}")
        return self.room(room_id, actor)

    @locked
    def revoke(self, room_id: str, actor: str, username: str) -> dict:
        self.require_owner(room_id, actor)
        if username == actor:
            raise RoomsError("INVALID", "owner cannot revoke itself")
        with self.db:
            self.db.execute(
                "UPDATE members SET active=0 WHERE room_id=? AND username=?",
                (room_id, username),
            )
            self.db.execute(
                "DELETE FROM leases WHERE room_id=? AND username=?", (room_id, username)
            )
            self._audit(actor, "room.revoke", f"{room_id}:{username}")
        return self.room(room_id, actor)

    @locked
    def close_room(self, room_id: str, actor: str) -> dict:
        self.require_owner(room_id, actor)
        with self.db:
            self.db.execute("UPDATE rooms SET state='closed' WHERE id=?", (room_id,))
            self.db.execute("DELETE FROM leases WHERE room_id=?", (room_id,))
            self._audit(actor, "room.close", room_id)
        return self.room(room_id, actor)

    def reopen_room(self, room_id: str, actor: str) -> dict:
        with self.lock, self.db:
            room = self.require_owner(room_id, actor)
            if room["state"] == "active":
                return room
            self.db.execute("UPDATE rooms SET state='active' WHERE id=?", (room_id,))
            # Reopening does not silently restore access for former collaborators.
            self.db.execute(
                "UPDATE members SET active=0 WHERE room_id=? AND role!='owner'", (room_id,)
            )
            self._audit(actor, "room.reopen", room_id)
        return self.room(room_id, actor)

    @locked
    def submission(self, room_id: str, actor: str, nonce: str, text: str) -> dict:
        self.require_active(room_id, actor)
        if not text.strip() or len(text.encode()) > 16 * 1024:
            raise RoomsError("INVALID", "message must be non-empty and <= 16 KiB")
        with self.db:
            current = self.db.execute(
                "SELECT * FROM submissions WHERE room_id=? AND nonce=?", (room_id, nonce)
            ).fetchone()
            if current:
                if current["actor"] != actor:
                    raise RoomsError("FORBIDDEN", "nonce belongs to another author")
                if current["text"] != text:
                    raise RoomsError("INVALID", "nonce already used with different text")
                return dict(current)
            message_id = "msg_" + uuid.uuid4().hex
            now = time.time()
            self.db.execute(
                "INSERT INTO submissions VALUES(?,?,?,?,?,?,?,?)",
                (room_id, nonce, actor, message_id, text, "pending", now, now),
            )
            self._audit(actor, "chat.send", room_id)
        return self.submission_by_nonce(room_id, actor, nonce)

    @locked
    def submissions(self, room_id: str, actor: str) -> list[dict]:
        self.require_active(room_id, actor)
        rows = self.db.execute(
            "SELECT * FROM submissions WHERE room_id=? AND actor=? ORDER BY created_at DESC LIMIT 25",
            (room_id, actor),
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    @locked
    def transition(self, room_id: str, actor: str, nonce: str, state: str) -> dict:
        room = self.require_active(room_id, actor)
        with self.db:
            row = self.db.execute(
                "SELECT * FROM submissions WHERE room_id=? AND nonce=?", (room_id, nonce)
            ).fetchone()
            if not row:
                raise RoomsError("NOT_FOUND", "submission not found")
            if row["actor"] != actor and not (
                room["role"] == "owner" and state == "cancelled"
            ):
                raise RoomsError("FORBIDDEN", "only the author can confirm this submission")
            allowed = {
                "pending": {"dispatching", "cancelled"},
                "dispatching": {"accepted", "uncertain"},
                "uncertain": {"accepted"},
                "accepted": set(),
                "cancelled": set(),
            }
            if state == row["state"]:
                return dict(row)
            if state not in allowed.get(row["state"], set()):
                raise RoomsError("INVALID", "invalid submission transition")
            self.db.execute(
                "UPDATE submissions SET state=?, updated_at=? WHERE room_id=? AND nonce=?",
                (state, time.time(), room_id, nonce),
            )
        return self.submission_by_nonce(room_id, actor, nonce)

    def finish_dispatch(self, room_id, nonce, state):
        """Record an already-started upstream call, even if access was revoked meanwhile."""
        if state not in {"accepted", "uncertain"}:
            raise ValueError("invalid dispatch result")
        with self.lock, self.db:
            self.db.execute(
                "UPDATE submissions SET state=?, updated_at=? WHERE room_id=? AND nonce=? AND state='dispatching'",
                (state, time.time(), room_id, nonce),
            )

    @locked
    def submission_by_nonce(self, room_id: str, actor: str, nonce: str) -> dict:
        self.require_active(room_id, actor)
        row = self.db.execute(
            "SELECT * FROM submissions WHERE room_id=? AND nonce=?", (room_id, nonce)
        ).fetchone()
        if not row:
            raise RoomsError("NOT_FOUND", "submission not found")
        return dict(row)

    def acquire_lease(self, project_id, path, room_id, actor, ttl=90):
        token = uuid.uuid4().hex
        with self.lock, self.db:
            self.require_active(room_id, actor)
            now = time.time()
            current = self.db.execute(
                "SELECT * FROM leases WHERE project_id=? AND path=?", (project_id, path)
            ).fetchone()
            if current and current["expires_at"] > now:
                if current["room_id"] != room_id or current["username"] != actor:
                    raise RoomsError("LOCKED", "file is reserved by another editor")
                self.db.execute(
                    "UPDATE leases SET expires_at=? WHERE project_id=? AND path=?",
                    (now + ttl, project_id, path),
                )
                return {"token": current["token"], "generation": current["generation"],
                        "expiresAt": now + ttl}
            generation = (current["generation"] + 1) if current else 1
            self.db.execute(
                "INSERT INTO leases VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(project_id,path) DO UPDATE SET room_id=excluded.room_id,"
                "username=excluded.username,token=excluded.token,generation=excluded.generation,"
                "expires_at=excluded.expires_at",
                (project_id, path, room_id, actor, token, generation, now + ttl),
            )
        return {"token": token, "generation": generation, "expiresAt": now + ttl}

    @locked
    def renew_lease(self, project_id, path, room_id, actor, token, ttl=90):
        lease = self.get_lease(project_id, path, room_id, actor, token)
        expires = time.time() + ttl
        with self.db:
            self.db.execute(
                "UPDATE leases SET expires_at=? WHERE project_id=? AND path=? AND token=?",
                (expires, project_id, path, token),
            )
        return {"token": token, "generation": lease["generation"],
                "previousGeneration": lease["generation"], "expiresAt": expires}

    @locked
    def get_lease(self, project_id, path, room_id, actor, token):
        self.require_active(room_id, actor)
        row = self.db.execute(
            "SELECT * FROM leases WHERE project_id=? AND path=? AND room_id=? "
            "AND username=? AND token=?", (project_id, path, room_id, actor, token)
        ).fetchone()
        if not row or row["expires_at"] <= time.time():
            raise RoomsError("LOCKED", "lease is missing or expired")
        return row

    @locked
    def release_lease(self, project_id, path, room_id, actor, token):
        self.get_lease(project_id, path, room_id, actor, token)
        with self.db:
            self.db.execute(
                "DELETE FROM leases WHERE project_id=? AND path=? AND token=?",
                (project_id, path, token),
            )
