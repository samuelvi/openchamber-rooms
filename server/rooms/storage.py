import fcntl
import sqlite3
import threading
import time
import uuid
from contextlib import ExitStack
from functools import wraps
from pathlib import Path

from .errors import RoomsError
from .limits import KIB, MAX_PROMPT_BYTES

RECENT_SUBMISSION_LIMIT = 25
LEASE_TTL_SECONDS = 90

PENDING = "pending"
DISPATCHING = "dispatching"
ACCEPTED = "accepted"
UNCERTAIN = "uncertain"
CANCELLED = "cancelled"
SUBMISSION_TRANSITIONS = {
    PENDING: (DISPATCHING, CANCELLED),
    DISPATCHING: (ACCEPTED, UNCERTAIN),
    UNCERTAIN: (ACCEPTED,),
}

VISIBLE_ROOMS = """
SELECT r.id, r.project_id, r.session_id, r.state, r.name, r.revision, r.session_title,
       viewer.role AS viewer_role, m.username, m.role
FROM rooms r
JOIN members viewer ON viewer.room_id=r.id AND viewer.username=? AND viewer.active=1
JOIN members m ON m.room_id=r.id AND m.active=1
"""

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
CREATE TABLE IF NOT EXISTS project_bindings (
  project_id TEXT PRIMARY KEY, directory TEXT NOT NULL, specs TEXT NOT NULL, endpoint TEXT NOT NULL
);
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
    def __init__(self, path: Path, bindings: dict[str, tuple[str, str, str]] | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with ExitStack() as cleanup:
            self.process_lock = cleanup.enter_context(path.with_suffix(path.suffix + ".lock").open("a"))
            try:
                fcntl.flock(self.process_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RoomsError("BUSY", "another Rooms process owns this database") from None
            self.db = sqlite3.connect(path, check_same_thread=False)
            cleanup.callback(self.db.close)
            self.db.row_factory = sqlite3.Row
            self._initialize(bindings)
            cleanup.pop_all()

    def _check_bindings(self, bindings: dict[str, tuple[str, str, str]] | None) -> None:
        # Refuse stale invitations before even migrating or recovering pending sends.
        tables = {row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "project_bindings" not in tables:
            if bindings and "rooms" in tables and self.db.execute("SELECT 1 FROM rooms LIMIT 1").fetchone():
                raise RoomsError("INVALID", "missing project bindings; use a fresh Rooms database")
            return
        if bindings is None:
            if self.db.execute("SELECT 1 FROM project_bindings LIMIT 1").fetchone():
                raise RoomsError("INVALID", "this database requires dedicated project agents")
            return
        for row in self.db.execute("""
            SELECT DISTINCT r.project_id, b.directory, b.specs, b.endpoint
            FROM rooms r LEFT JOIN project_bindings b ON b.project_id=r.project_id
        """):
            if bindings.get(row[0]) != tuple(row[1:]):
                raise RoomsError("INVALID", "project binding changed or missing; use a fresh Rooms database")

    def _initialize(self, bindings: dict[str, tuple[str, str, str]] | None) -> None:
        # Even enabling WAL in SCHEMA modifies the database on disk.
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            raise RoomsError("INVALID", "database requires a newer Rooms server")
        self._check_bindings(bindings)
        self.db.executescript(SCHEMA)
        if version == 0:
            self.db.executescript("""
                BEGIN IMMEDIATE;
                ALTER TABLE rooms ADD COLUMN name TEXT NOT NULL DEFAULT '';
                ALTER TABLE rooms ADD COLUMN session_title TEXT NOT NULL DEFAULT '';
                ALTER TABLE rooms ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
                UPDATE rooms SET name=project_id || ' · ' || session_id, session_title=session_id;
                PRAGMA user_version=1;
                COMMIT;
            """)
        if bindings is not None:
            self.db.execute("DELETE FROM project_bindings")
            self.db.executemany("INSERT INTO project_bindings VALUES (?,?,?,?)",
                                [(key, *values) for key, values in bindings.items()])
        # A previous process may have stopped after upstream acceptance.
        self.db.execute("UPDATE submissions SET state=? WHERE state=?", (UNCERTAIN, DISPATCHING))
        self.db.commit()

    def _audit(self, actor: str, action: str, target: str, result: str = "ok"):
        self.db.execute(
            "INSERT INTO audit(actor, action, target, result, created_at) VALUES(?,?,?,?,?)",
            (actor, action, target, result, time.time()),
        )

    def create_room(self, project_id: str, session_id: str, owner: str, name: str, title: str) -> dict:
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
                "INSERT INTO rooms(id,project_id,session_id,owner,state,created_at,name,session_title) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (room_id, project_id, session_id, owner, "active", time.time(), name, title),
            )
            self.db.execute(
                "INSERT INTO members VALUES(?,?,?,?,?)",
                (room_id, owner, "owner", 1, time.time()),
            )
            self._audit(owner, "room.share", room_id)
        return self.room(room_id, owner)

    @staticmethod
    def _rooms(rows: sqlite3.Cursor) -> list[dict]:
        rooms: dict[str, dict] = {}
        for row in rows:
            room_id = row["id"]
            if room_id not in rooms:
                rooms[room_id] = {
                    "id": room_id, "projectId": row["project_id"],
                    "name": row["name"], "revision": row["revision"], "sessionTitle": row["session_title"],
                    "sessionId": row["session_id"], "state": row["state"],
                    "role": row["viewer_role"], "members": [],
                }
            rooms[room_id]["members"].append({"username": row["username"], "role": row["role"]})
        return list(rooms.values())

    @locked
    def room(self, room_id: str, actor: str) -> dict:
        rows = self.db.execute(VISIBLE_ROOMS + "WHERE r.id=? ORDER BY m.username", (actor, room_id))
        rooms = self._rooms(rows)
        if rooms:
            return rooms[0]
        if self.db.execute("SELECT 1 FROM rooms WHERE id=?", (room_id,)).fetchone():
            raise RoomsError("FORBIDDEN", "not a room member")
        raise RoomsError("NOT_FOUND", "room not found")

    @locked
    def list_rooms(self, actor: str) -> list[dict]:
        rows = self.db.execute(VISIBLE_ROOMS + "ORDER BY r.created_at DESC, r.id, m.username", (actor,))
        return self._rooms(rows)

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

    def _check_revision(self, room_id: str, actor: str, revision: int):
        room = self.require_owner(room_id, actor)
        if type(revision) is not int or room["revision"] != revision:
            raise RoomsError("STALE_VERSION", "Room changed. Refresh and try again.")

    def rename_room(self, room_id: str, actor: str, revision: int, name: str) -> dict:
        with self.lock, self.db:
            self._check_revision(room_id, actor, revision)
            self.db.execute("UPDATE rooms SET name=?, revision=revision+1 WHERE id=?", (name, room_id))
            self._audit(actor, "room.update", room_id)
            return self.room(room_id, actor)

    def delete_room(self, room_id: str, actor: str, revision: int) -> dict:
        with self.lock, self.db:
            self._check_revision(room_id, actor, revision)
            if self.db.execute("SELECT 1 FROM submissions WHERE room_id=? AND state=?",
                               (room_id, DISPATCHING)).fetchone():
                raise RoomsError("BUSY", "A message is being sent. Try again shortly.")
            self.db.execute("DELETE FROM leases WHERE room_id=?", (room_id,))
            self.db.execute("DELETE FROM submissions WHERE room_id=?", (room_id,))
            self.db.execute("DELETE FROM members WHERE room_id=?", (room_id,))
            self.db.execute("DELETE FROM rooms WHERE id=?", (room_id,))
            self._audit(actor, "room.delete", room_id)
            return {"deleted": room_id}

    @locked
    def add_member(self, room_id: str, actor: str, username: str) -> dict:
        if username == actor:
            raise RoomsError("INVALID", "owner already belongs to this room")
        if self.require_owner(room_id, actor)["state"] != "active":
            raise RoomsError("INVALID", "room is closed")
        with self.db:
            self.db.execute(
                "INSERT INTO members VALUES(?,?,?,?,?) "
                "ON CONFLICT(room_id, username) DO UPDATE SET active=1",
                (room_id, username, "member", 1, time.time()),
            )
            self.db.execute("UPDATE rooms SET revision=revision+1 WHERE id=?", (room_id,))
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
            self.db.execute("UPDATE rooms SET revision=revision+1 WHERE id=?", (room_id,))
            self._audit(actor, "room.revoke", f"{room_id}:{username}")
        return self.room(room_id, actor)

    @locked
    def close_room(self, room_id: str, actor: str) -> dict:
        self.require_owner(room_id, actor)
        with self.db:
            self.db.execute("UPDATE rooms SET state='closed', revision=revision+1 WHERE id=?", (room_id,))
            self.db.execute("DELETE FROM leases WHERE room_id=?", (room_id,))
            self._audit(actor, "room.close", room_id)
        return self.room(room_id, actor)

    def reopen_room(self, room_id: str, actor: str) -> dict:
        with self.lock, self.db:
            room = self.require_owner(room_id, actor)
            if room["state"] == "active":
                return room
            self.db.execute("UPDATE rooms SET state='active', revision=revision+1 WHERE id=?", (room_id,))
            # Reopening does not silently restore access for former collaborators.
            self.db.execute(
                "UPDATE members SET active=0 WHERE room_id=? AND role!='owner'", (room_id,)
            )
            self._audit(actor, "room.reopen", room_id)
        return self.room(room_id, actor)

    def _find_submission(self, room_id: str, nonce: str) -> dict | None:
        row = self.db.execute(
            "SELECT * FROM submissions WHERE room_id=? AND nonce=?", (room_id, nonce)
        ).fetchone()
        return dict(row) if row else None

    def _require_submission(self, room_id: str, nonce: str) -> dict:
        submission = self._find_submission(room_id, nonce)
        if submission is None:
            raise RoomsError("NOT_FOUND", "submission not found")
        return submission

    def _prepare_submission(self, room_id: str, actor: str, nonce: str, text: str) -> dict:
        self.require_active(room_id, actor)
        if not text.strip() or len(text.encode()) > MAX_PROMPT_BYTES:
            raise RoomsError("INVALID", f"message must be non-empty and <= {MAX_PROMPT_BYTES // KIB} KiB")
        current = self._find_submission(room_id, nonce)
        if current:
            if current["actor"] != actor:
                raise RoomsError("FORBIDDEN", "nonce belongs to another author")
            if current["text"] != text:
                raise RoomsError("INVALID", "nonce already used with different text")
            return current
        message_id = "msg_" + uuid.uuid4().hex
        now = time.time()
        self.db.execute(
            "INSERT INTO submissions VALUES(?,?,?,?,?,?,?,?)",
            (room_id, nonce, actor, message_id, text, PENDING, now, now),
        )
        self._audit(actor, "chat.send", room_id)
        return self._require_submission(room_id, nonce)

    @locked
    def room_and_submissions(self, room_id: str, actor: str) -> tuple[dict, list[dict]]:
        room = self.require_active(room_id, actor)
        rows = self.db.execute(
            "SELECT * FROM submissions WHERE room_id=? AND actor=? ORDER BY created_at DESC LIMIT ?",
            (room_id, actor, RECENT_SUBMISSION_LIMIT),
        ).fetchall()
        return room, [dict(row) for row in reversed(rows)]

    def claim_submission(self, room_id: str, actor: str, nonce: str, text: str) -> tuple[dict, bool]:
        """Only the caller that moves a pending submission to dispatching may send it."""
        # A crash before dispatch must not leave a pending nonce with no sender.
        with self.lock, self.db:
            row = self._prepare_submission(room_id, actor, nonce, text)
            if row["state"] == CANCELLED:
                raise RoomsError("INVALID", "submission was cancelled")
            if row["state"] != PENDING:
                return row, False
            return self._transition(row, DISPATCHING), True

    def transition(self, room_id: str, actor: str, nonce: str, state: str) -> dict:
        with self.lock, self.db:
            room = self.require_active(room_id, actor)
            row = self._require_submission(room_id, nonce)
            if row["actor"] != actor and not (room["role"] == "owner" and state == CANCELLED):
                raise RoomsError("FORBIDDEN", "only the author can confirm this submission")
            return self._transition(row, state)

    def _transition(self, row: dict, state: str) -> dict:
        if state == row["state"]:
            return row
        if state not in SUBMISSION_TRANSITIONS.get(row["state"], ()):
            raise RoomsError("INVALID", "invalid submission transition")
        now = time.time()
        self.db.execute(
            "UPDATE submissions SET state=?, updated_at=? WHERE room_id=? AND nonce=?",
            (state, now, row["room_id"], row["nonce"]),
        )
        return {**row, "state": state, "updated_at": now}

    def finish_dispatch(self, room_id, nonce, state):
        """Record an already-started upstream call, even if access was revoked meanwhile."""
        if state not in SUBMISSION_TRANSITIONS[DISPATCHING]:
            raise ValueError("invalid dispatch result")
        with self.lock, self.db:
            self.db.execute(
                "UPDATE submissions SET state=?, updated_at=? WHERE room_id=? AND nonce=? AND state=?",
                (state, time.time(), room_id, nonce, DISPATCHING),
            )

    @locked
    def submission_by_nonce(self, room_id: str, actor: str, nonce: str) -> dict:
        self.require_active(room_id, actor)
        return self._require_submission(room_id, nonce)

    def _extend_lease(self, lease: sqlite3.Row, expires_at: float) -> dict:
        self.db.execute(
            "UPDATE leases SET expires_at=? WHERE project_id=? AND path=? AND token=?",
            (expires_at, lease["project_id"], lease["path"], lease["token"]),
        )
        return {"token": lease["token"], "generation": lease["generation"], "expiresAt": expires_at}

    def acquire_lease(self, project_id, path, room_id, actor, ttl=LEASE_TTL_SECONDS):
        with self.lock, self.db:
            self.require_active(room_id, actor)
            now = time.time()
            expires_at = now + ttl
            current = self.db.execute(
                "SELECT * FROM leases WHERE project_id=? AND path=?", (project_id, path)
            ).fetchone()
            if current and current["expires_at"] > now:
                if current["room_id"] != room_id or current["username"] != actor:
                    raise RoomsError("LOCKED", "file is reserved by another editor")
                return self._extend_lease(current, expires_at)
            token = uuid.uuid4().hex
            generation = (current["generation"] + 1) if current else 1
            self.db.execute(
                "INSERT INTO leases VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(project_id,path) DO UPDATE SET room_id=excluded.room_id,"
                "username=excluded.username,token=excluded.token,generation=excluded.generation,"
                "expires_at=excluded.expires_at",
                (project_id, path, room_id, actor, token, generation, expires_at),
            )
        return {"token": token, "generation": generation, "expiresAt": expires_at}

    def renew_lease(self, project_id, path, room_id, actor, token, ttl=LEASE_TTL_SECONDS):
        with self.lock, self.db:
            lease = self.get_lease(project_id, path, room_id, actor, token)
            return self._extend_lease(lease, time.time() + ttl)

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
