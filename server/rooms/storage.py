from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from .errors import RoomsError


SCHEMA = """
PRAGMA journal_mode=WAL;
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
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, actor TEXT NOT NULL,
  action TEXT NOT NULL, target TEXT NOT NULL, result TEXT NOT NULL,
  created_at REAL NOT NULL
);
"""


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def _audit(self, actor: str, action: str, target: str, result: str = "ok"):
        self.db.execute(
            "INSERT INTO audit(actor, action, target, result, created_at) VALUES(?,?,?,?,?)",
            (actor, action, target, result, time.time()),
        )

    def create_room(self, project_id: str, session_id: str, owner: str) -> dict:
        room_id = "room_" + uuid.uuid4().hex
        with self.lock, self.db:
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
        return {
            "id": row["id"], "projectId": row["project_id"],
            "sessionId": row["session_id"], "state": row["state"],
            "role": member["role"],
            "members": [{"username": m["username"], "role": m["role"]} for m in members],
        }

    def list_rooms(self, actor: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT r.id FROM rooms r JOIN members m ON m.room_id=r.id "
            "WHERE m.username=? AND m.active=1 ORDER BY r.created_at DESC", (actor,)
        ).fetchall()
        return [self.room(row["id"], actor) for row in rows]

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

    def add_member(self, room_id: str, actor: str, username: str) -> dict:
        room = self.require_owner(room_id, actor)
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO members VALUES(?,?,?,?,?) "
                "ON CONFLICT(room_id, username) DO UPDATE SET active=1",
                (room_id, username, "member", 1, time.time()),
            )
            self._audit(actor, "room.invite", f"{room_id}:{username}")
        return self.room(room_id, actor)

    def revoke(self, room_id: str, actor: str, username: str) -> dict:
        self.require_owner(room_id, actor)
        if username == actor:
            raise RoomsError("INVALID", "owner cannot revoke itself")
        with self.lock, self.db:
            self.db.execute(
                "UPDATE members SET active=0 WHERE room_id=? AND username=?",
                (room_id, username),
            )
            self.db.execute(
                "DELETE FROM leases WHERE room_id=? AND username=?", (room_id, username)
            )
            self._audit(actor, "room.revoke", f"{room_id}:{username}")
        return self.room(room_id, actor)

    def close_room(self, room_id: str, actor: str) -> dict:
        self.require_owner(room_id, actor)
        with self.lock, self.db:
            self.db.execute("UPDATE rooms SET state='closed' WHERE id=?", (room_id,))
            self.db.execute("DELETE FROM leases WHERE room_id=?", (room_id,))
            self._audit(actor, "room.close", room_id)
        return self.room(room_id, actor)

    def submission(self, room_id: str, actor: str, nonce: str, text: str) -> dict:
        self.require_active(room_id, actor)
        if not text.strip() or len(text.encode()) > 16 * 1024:
            raise RoomsError("INVALID", "message must be non-empty and <= 16 KiB")
        with self.lock, self.db:
            current = self.db.execute(
                "SELECT * FROM submissions WHERE room_id=? AND nonce=?", (room_id, nonce)
            ).fetchone()
            if current:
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
        return self.submission(room_id, actor, nonce, text)

    def submissions(self, room_id: str, actor: str) -> list[dict]:
        self.require_active(room_id, actor)
        return [
            dict(row) for row in self.db.execute(
                "SELECT * FROM submissions WHERE room_id=? ORDER BY created_at", (room_id,)
            ).fetchall()
        ]

    def transition(self, room_id: str, actor: str, nonce: str, state: str) -> dict:
        room = self.require_active(room_id, actor)
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT * FROM submissions WHERE room_id=? AND nonce=?", (room_id, nonce)
            ).fetchone()
            if not row:
                raise RoomsError("NOT_FOUND", "submission not found")
            if row["actor"] != actor and not (
                room["role"] == "owner" and state == "cancelled"
            ):
                raise RoomsError("FORBIDDEN", "only the author can confirm this submission")
            self.db.execute(
                "UPDATE submissions SET state=?, updated_at=? WHERE room_id=? AND nonce=?",
                (state, time.time(), room_id, nonce),
            )
        return self.submission_by_nonce(room_id, actor, nonce)

    def submission_by_nonce(self, room_id: str, actor: str, nonce: str) -> dict:
        self.require_active(room_id, actor)
        row = self.db.execute(
            "SELECT * FROM submissions WHERE room_id=? AND nonce=?", (room_id, nonce)
        ).fetchone()
        if not row:
            raise RoomsError("NOT_FOUND", "submission not found")
        return dict(row)

    def acquire_lease(self, project_id, path, room_id, actor, ttl=90):
        self.require_active(room_id, actor)
        now = time.time()
        token = uuid.uuid4().hex
        with self.lock, self.db:
            current = self.db.execute(
                "SELECT * FROM leases WHERE project_id=? AND path=?", (project_id, path)
            ).fetchone()
            if current and current["expires_at"] > now and current["room_id"] != room_id:
                raise RoomsError("LOCKED", "file is reserved by another room")
            generation = (current["generation"] + 1) if current else 1
            self.db.execute(
                "INSERT INTO leases VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(project_id,path) DO UPDATE SET room_id=excluded.room_id,"
                "username=excluded.username,token=excluded.token,generation=excluded.generation,"
                "expires_at=excluded.expires_at",
                (project_id, path, room_id, actor, token, generation, now + ttl),
            )
        return {"token": token, "generation": generation, "expiresAt": now + ttl}

    def get_lease(self, project_id, path, room_id, actor, token):
        self.require_active(room_id, actor)
        row = self.db.execute(
            "SELECT * FROM leases WHERE project_id=? AND path=? AND room_id=? "
            "AND username=? AND token=?", (project_id, path, room_id, actor, token)
        ).fetchone()
        if not row or row["expires_at"] <= time.time():
            raise RoomsError("LOCKED", "lease is missing or expired")
        return row

    def release_lease(self, project_id, path, room_id, actor, token):
        self.get_lease(project_id, path, room_id, actor, token)
        with self.lock, self.db:
            self.db.execute(
                "DELETE FROM leases WHERE project_id=? AND path=? AND token=?",
                (project_id, path, token),
            )
