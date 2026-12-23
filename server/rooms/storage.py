import fcntl
import sqlite3
import threading
import time
import uuid
from contextlib import ExitStack
from functools import wraps
from pathlib import Path

from .errors import RoomsError
from .identity import Identity
from .limits import KIB, MAX_PROMPT_BYTES
from .migration import ACCESS_SCHEMA, SCHEMA_VERSION, check_owner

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

VISIBLE_PROJECTS = """
SELECT p.room_id, p.project_id, p.session_id, p.session_title
FROM additional_projects p
JOIN members viewer ON viewer.room_id=p.room_id AND viewer.username=? AND viewer.active=1
"""

SHARED_SESSION = """
SELECT id, project_id, state FROM rooms WHERE session_id=?
UNION ALL SELECT r.id, a.project_id, r.state FROM additional_projects a
JOIN rooms r ON r.id=a.room_id WHERE a.session_id=?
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
CREATE TABLE IF NOT EXISTS additional_projects (
  room_id TEXT NOT NULL REFERENCES rooms(id) ON DELETE CASCADE,
  project_id TEXT NOT NULL, session_id TEXT NOT NULL UNIQUE, session_title TEXT NOT NULL,
  PRIMARY KEY(room_id, project_id)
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
    def __init__(self, path: Path, bindings: dict[str, tuple[str, str, str]] | None = None,
                 owner: Identity | None = None):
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
            self._initialize(bindings, owner)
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
        projects = "SELECT project_id FROM rooms"
        if "additional_projects" in tables:
            projects += " UNION SELECT project_id FROM additional_projects"
        for row in self.db.execute(f"""
            SELECT DISTINCT r.project_id, b.directory, b.specs, b.endpoint
            FROM ({projects}) r LEFT JOIN project_bindings b ON b.project_id=r.project_id
        """):
            if bindings.get(row[0]) != tuple(row[1:]):
                raise RoomsError("INVALID", "project binding changed or missing; use a fresh Rooms database")

    def _initialize(self, bindings: dict[str, tuple[str, str, str]] | None, owner: Identity | None) -> None:
        # Even enabling WAL in SCHEMA modifies the database on disk.
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise RoomsError("INVALID", "database requires a newer Rooms server")
        self._check_bindings(bindings)
        if owner:
            check_owner(self.db, version, owner)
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
        if version < 2:
            self.db.executescript("""
                BEGIN IMMEDIATE;
                ALTER TABLE submissions ADD COLUMN session_id TEXT NOT NULL DEFAULT '';
                UPDATE submissions SET session_id=(SELECT session_id FROM rooms WHERE id=submissions.room_id);
                PRAGMA user_version=2;
                COMMIT;
            """)
        if version < 3:
            self.db.executescript(ACCESS_SCHEMA)
        if owner:
            self.db.execute("INSERT OR IGNORE INTO installation VALUES(1,?,?)", (owner.username, owner.uid))
        if bindings is not None:
            self.db.execute("DELETE FROM project_bindings")
            self.db.executemany("INSERT INTO project_bindings VALUES (?,?,?,?)",
                                [(key, *values) for key, values in bindings.items()])
        # A previous process may have stopped after upstream acceptance.
        self.db.execute("UPDATE submissions SET state=? WHERE state=?", (UNCERTAIN, DISPATCHING))
        self.db.commit()

    def transfer_owner(self, current: Identity, successor: Identity) -> None:
        """Offline operation. Reconfirm every grant under the new authority."""
        with self.lock, self.db:
            check_owner(self.db, SCHEMA_VERSION, current)
            if successor.uid == current.uid or successor.username == current.username:
                raise RoomsError("INVALID", "choose a different account")
            self.db.execute("UPDATE installation SET owner=?,uid=?", (successor.username, successor.uid))
            self.db.execute("DELETE FROM leases")
            self.db.execute("DELETE FROM room_access_codes")
            self.resolve_pending("invalidated")
            self.db.execute("UPDATE members SET active=0,role='member'")
            self.db.execute("INSERT OR REPLACE INTO members SELECT id,?,'owner',1,? FROM rooms",
                            (successor.username, time.time()))
            self.db.execute("UPDATE rooms SET owner=?,revision=revision+1", (successor.username,))
            self.db.execute("DELETE FROM accounts WHERE username=?", (successor.username,))
            self.db.execute("DELETE FROM notifications WHERE username IN (?,?)", (current.username, successor.username))
            self._audit(current.username, "owner.transfer", successor.username)

    def notify(self, username: str, event: str, target: str) -> None:
        self.db.execute("INSERT INTO notifications(username,event,target,created_at) VALUES(?,?,?,?)",
                        (username, event, target, time.time()))

    def resolve_pending(self, state: str, *, room: str | None = None, username: str | None = None,
                        request: str | None = None, expired: bool = False, actor: str = "system") -> None:
        filters = ["state='pending'"]
        params: list[str | float] = []
        for column, value in (("room_id", room), ("username", username), ("id", request)):
            if value is not None:
                filters.append(f"{column}=?")
                params.append(value)
        now = time.time()
        if expired:
            filters.append("expires_at<=?")
            params.append(now)
        rows = self.db.execute(
            "UPDATE access_requests SET state=CASE WHEN expires_at<=? THEN 'expired' ELSE ? END,resolved_at=? WHERE "
            + " AND ".join(filters) + " RETURNING id,username,state", (now, state, now, *params))
        for row in rows:
            event = f"access.{row['state']}"
            self._audit("system" if row["state"] == "expired" else actor, event, row["id"])
            self.notify(row["username"], event, row["id"])
            if request and row["state"] != state:
                raise RoomsError("NOT_FOUND", "pending request not found")

    def invalidate_user(self, username: str, actor: str, reason: str) -> None:
        rooms = self.db.execute("SELECT room_id FROM members WHERE username=? AND active=1 AND role='member'",
                                (username,)).fetchall()
        for row in rooms:
            self._remove_member(row[0], actor, username, reason)
        self.resolve_pending("invalidated", username=username, actor=actor)
        self.db.execute("DELETE FROM leases WHERE username=?", (username,))

    def _audit(self, actor: str, action: str, target: str, result: str = "ok"):
        self.db.execute(
            "INSERT INTO audit(actor, action, target, result, created_at) VALUES(?,?,?,?,?)",
            (actor, action, target, result, time.time()),
        )

    def create_room(self, project_id: str, session_id: str, owner: str, name: str, title: str) -> dict:
        room_id = "room_" + uuid.uuid4().hex
        with self.lock, self.db:
            existing = self.db.execute(SHARED_SESSION, (session_id, session_id)).fetchone()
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

    def _rooms(self, actor: str, room_id: str | None = None) -> list[dict]:
        # Fetch members and projects separately to avoid multiplying their rows.
        params = (actor,) if room_id is None else (actor, room_id)
        scope = "" if room_id is None else "WHERE viewer.room_id=? "
        rows = self.db.execute(VISIBLE_ROOMS + scope + "ORDER BY r.created_at DESC, r.id, m.username", params)
        rooms: dict[str, dict] = {}
        for row in rows:
            key = row["id"]
            if key not in rooms:
                project = {"projectId": row["project_id"], "sessionId": row["session_id"],
                           "sessionTitle": row["session_title"]}
                rooms[key] = {
                    "id": key, **project, "projects": [project],
                    "name": row["name"], "revision": row["revision"], "state": row["state"],
                    "role": row["viewer_role"], "members": [],
                }
            rooms[key]["members"].append({"username": row["username"], "role": row["role"]})
        if rooms:
            for row in self.db.execute(VISIBLE_PROJECTS + scope + "ORDER BY p.room_id, p.project_id", params):
                rooms[row["room_id"]]["projects"].append({
                    "projectId": row["project_id"], "sessionId": row["session_id"], "sessionTitle": row["session_title"],
                })
        return list(rooms.values())

    @locked
    def room(self, room_id: str, actor: str) -> dict:
        rooms = self._rooms(actor, room_id)
        if rooms:
            return rooms[0]
        if not self.db.execute("SELECT 1 FROM installation WHERE owner=?", (actor,)).fetchone():
            raise RoomsError("FORBIDDEN", "not a room member")
        raise RoomsError("NOT_FOUND", "room not found")

    @locked
    def list_rooms(self, actor: str) -> list[dict]:
        return self._rooms(actor)

    @locked
    def assigned_projects(self, actor: str) -> set[str]:
        rows = self.db.execute("""
            WITH active AS (
                SELECT r.id, r.project_id FROM rooms r JOIN members m ON r.id=m.room_id
                WHERE r.state='active' AND m.username=? AND m.active=1
            )
            SELECT project_id FROM active
            UNION SELECT p.project_id FROM additional_projects p JOIN active a ON a.id=p.room_id
        """, (actor,))
        return {row[0] for row in rows}

    def require_owner(self, room_id: str, actor: str) -> dict:
        room = self.room(room_id, actor)
        if room["role"] != "owner":
            raise RoomsError("FORBIDDEN", "owner role required")
        return room

    def require_active(self, room_id: str, actor: str, project: str | None = None, session: str | None = None) -> dict:
        room = self.room(room_id, actor)
        if room["state"] != "active":
            raise RoomsError("INVALID", "room is closed")
        if project is not None or session is not None:
            for target in room["projects"]:
                if ((project is None or project == target["projectId"])
                        and (session is None or session == target["sessionId"])):
                    return room | target
            raise RoomsError("FORBIDDEN", "project or session is not part of this room")
        return room

    def change_project(self, room_id: str, actor: str, revision: int, project: str,
                       session: str | None = None, title: str = "") -> dict:
        with self.lock, self.db:
            room = self.check_revision(room_id, actor, revision)
            if room["state"] != "active":
                raise RoomsError("INVALID", "room is closed")
            targets = {item["projectId"]: item for item in room["projects"]}
            if session is not None:
                used = self.db.execute(SHARED_SESSION, (session, session)).fetchone()
                if project in targets or used:
                    raise RoomsError("INVALID", "Choose another project and an unshared session.")
                self.db.execute("INSERT INTO additional_projects VALUES(?,?,?,?)", (room_id, project, session, title))
                action = "project.add"
            else:
                if project not in targets or len(targets) == 1:
                    raise RoomsError("INVALID", "Keep at least one project in the room.")
                session_id = targets[project]["sessionId"]
                if self.db.execute("SELECT 1 FROM submissions WHERE room_id=? AND session_id=? AND state=?",
                                   (room_id, session_id, DISPATCHING)).fetchone():
                    raise RoomsError("BUSY", "A message is being sent. Try again shortly.")
                self.db.execute("DELETE FROM leases WHERE room_id=? AND project_id=?", (room_id, project))
                self.db.execute("DELETE FROM submissions WHERE room_id=? AND session_id=?", (room_id, session_id))
                remove = project
                if project == room["projectId"]:
                    replacement = room["projects"][1]
                    remove = replacement["projectId"]
                    self.db.execute("UPDATE rooms SET project_id=?, session_id=?, session_title=? WHERE id=?",
                                    (remove, replacement["sessionId"], replacement["sessionTitle"], room_id))
                self.db.execute("DELETE FROM additional_projects WHERE room_id=? AND project_id=?", (room_id, remove))
                action = "project.remove"
            self.db.execute("UPDATE rooms SET revision=revision+1 WHERE id=?", (room_id,))
            self._audit(actor, action, f"{room_id}:{project}")
            return self.room(room_id, actor)

    def check_revision(self, room_id: str, actor: str, revision: int) -> dict:
        room = self.require_owner(room_id, actor)
        if type(revision) is not int or room["revision"] != revision:
            raise RoomsError("STALE_VERSION", "Room changed. Refresh and try again.")
        return room

    def rename_room(self, room_id: str, actor: str, revision: int, name: str) -> dict:
        with self.lock, self.db:
            self.check_revision(room_id, actor, revision)
            self.db.execute("UPDATE rooms SET name=?, revision=revision+1 WHERE id=?", (name, room_id))
            self._audit(actor, "room.update", room_id)
            return self.room(room_id, actor)

    def delete_room(self, room_id: str, actor: str, revision: int) -> dict:
        with self.lock, self.db:
            self.check_revision(room_id, actor, revision)
            if self.db.execute("SELECT 1 FROM submissions WHERE room_id=? AND state=?",
                               (room_id, DISPATCHING)).fetchone():
                raise RoomsError("BUSY", "A message is being sent. Try again shortly.")
            self.db.execute("DELETE FROM leases WHERE room_id=?", (room_id,))
            self.resolve_pending("invalidated", room=room_id, actor=actor)
            self.db.execute("DELETE FROM submissions WHERE room_id=?", (room_id,))
            self.db.execute("DELETE FROM members WHERE room_id=?", (room_id,))
            self.db.execute("DELETE FROM rooms WHERE id=?", (room_id,))
            self._audit(actor, "room.delete", room_id)
            return {"deleted": room_id}

    def grant(self, room_id: str, actor: str, username: str, action: str) -> None:
        if username == actor:
            raise RoomsError("INVALID", "owner already belongs to this room")
        room = self.require_owner(room_id, actor)
        if room["state"] != "active":
            raise RoomsError("INVALID", "room is closed")
        if any(member["username"] == username for member in room["members"]):
            return
        self.db.execute(
            "INSERT INTO members VALUES(?,?,?,?,?) "
            "ON CONFLICT(room_id, username) DO UPDATE SET active=1,created_at=excluded.created_at",
            (room_id, username, "member", 1, time.time()),
        )
        self.db.execute("UPDATE rooms SET revision=revision+1 WHERE id=?", (room_id,))
        self._audit(actor, action, f"{room_id}:{username}")
        self.notify(username, action, room_id)

    def add_member(self, room_id: str, actor: str, username: str) -> dict:
        with self.lock, self.db:
            self.grant(room_id, actor, username, "room.invite")
            self.resolve_pending("invalidated", room=room_id, username=username, actor=actor)
        return self.room(room_id, actor)

    def _remove_member(self, room_id: str, actor: str, username: str, action: str) -> None:
        changed = self.db.execute(
            "UPDATE members SET active=0 WHERE room_id=? AND username=? AND active=1 AND role='member'",
            (room_id, username))
        if not changed.rowcount:
            raise RoomsError("FORBIDDEN", "active membership required")
        self.db.execute("DELETE FROM leases WHERE room_id=? AND username=?", (room_id, username))
        self.db.execute("UPDATE rooms SET revision=revision+1 WHERE id=?", (room_id,))
        self._audit(actor, action, f"{room_id}:{username}")
        self.notify(username, action, room_id)

    def leave(self, room_id: str, actor: str) -> None:
        with self.lock, self.db:
            self._remove_member(room_id, actor, actor, "room.leave")

    @locked
    def revoke(self, room_id: str, actor: str, username: str) -> dict:
        self.require_owner(room_id, actor)
        if username == actor:
            raise RoomsError("INVALID", "owner cannot revoke itself")
        with self.db:
            self._remove_member(room_id, actor, username, "room.revoke")
        return self.room(room_id, actor)

    @locked
    def close_room(self, room_id: str, actor: str) -> dict:
        self.require_owner(room_id, actor)
        with self.db:
            self.db.execute("UPDATE rooms SET state='closed', revision=revision+1 WHERE id=?", (room_id,))
            self.db.execute("DELETE FROM room_access_codes WHERE room_id=?", (room_id,))
            self.resolve_pending("invalidated", room=room_id, actor=actor)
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

    def _prepare_submission(self, room_id: str, actor: str, nonce: str, text: str, session: str | None = None) -> dict:
        target = self.require_active(room_id, actor, session=session)
        if not text.strip() or len(text.encode()) > MAX_PROMPT_BYTES:
            raise RoomsError("INVALID", f"message must be non-empty and <= {MAX_PROMPT_BYTES // KIB} KiB")
        current = self._find_submission(room_id, nonce)
        if current:
            if current["actor"] != actor or current["session_id"] != target["sessionId"]:
                raise RoomsError("FORBIDDEN", "nonce belongs to another author")
            if current["text"] != text:
                raise RoomsError("INVALID", "nonce already used with different text")
            return current
        message_id = "msg_" + uuid.uuid4().hex
        now = time.time()
        self.db.execute(
            "INSERT INTO submissions VALUES(?,?,?,?,?,?,?,?,?)",
            (room_id, nonce, actor, message_id, text, PENDING, now, now, target["sessionId"]),
        )
        self._audit(actor, "chat.send", room_id)
        return self._require_submission(room_id, nonce)

    @locked
    def room_and_submissions(self, room_id: str, actor: str, session: str | None = None) -> tuple[dict, list[dict]]:
        room = self.require_active(room_id, actor, session=session)
        rows = self.db.execute(
            "SELECT * FROM submissions WHERE room_id=? AND actor=? AND session_id=? ORDER BY created_at DESC LIMIT ?",
            (room_id, actor, room["sessionId"], RECENT_SUBMISSION_LIMIT),
        ).fetchall()
        return room, [dict(row) for row in reversed(rows)]

    def claim_submission(self, room_id: str, actor: str, nonce: str, text: str,
                         session: str | None = None) -> tuple[dict, bool]:
        """Only the caller that moves a pending submission to dispatching may send it."""
        # A crash before dispatch must not leave a pending nonce with no sender.
        with self.lock, self.db:
            row = self._prepare_submission(room_id, actor, nonce, text, session)
            if row["state"] == CANCELLED:
                raise RoomsError("INVALID", "submission was cancelled")
            if row["state"] != PENDING:
                return row, False
            return self._transition(row, DISPATCHING), True

    def transition(self, room_id: str, actor: str, nonce: str, state: str, session: str | None = None) -> dict:
        with self.lock, self.db:
            room = self.require_active(room_id, actor)
            row = self.submission_by_nonce(room_id, actor, nonce, session)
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
    def submission_by_nonce(self, room_id: str, actor: str, nonce: str, session: str | None = None) -> dict:
        self.require_active(room_id, actor)
        row = self._require_submission(room_id, nonce)
        if session is not None and row["session_id"] != session:
            raise RoomsError("FORBIDDEN", "submission belongs to another session")
        return row

    def _extend_lease(self, lease: sqlite3.Row, expires_at: float) -> dict:
        self.db.execute(
            "UPDATE leases SET expires_at=? WHERE project_id=? AND path=? AND token=?",
            (expires_at, lease["project_id"], lease["path"], lease["token"]),
        )
        return {"token": lease["token"], "generation": lease["generation"], "expiresAt": expires_at}

    def acquire_lease(self, project_id, path, room_id, actor, ttl=LEASE_TTL_SECONDS):
        with self.lock, self.db:
            self.require_active(room_id, actor, project_id)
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
        self.require_active(room_id, actor, project_id)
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
