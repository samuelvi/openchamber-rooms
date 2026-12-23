"""Installation identity and access policy, introduced in schema 3."""

import sqlite3

from .errors import RoomsError
from .identity import Identity

SCHEMA_VERSION = 3

ACCESS_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE installation (
  id INTEGER PRIMARY KEY CHECK(id=1), owner TEXT NOT NULL, uid INTEGER NOT NULL
);
CREATE TABLE accounts (
  username TEXT PRIMARY KEY, uid INTEGER NOT NULL, suspended INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE room_access_codes (
  room_id TEXT PRIMARY KEY REFERENCES rooms(id) ON DELETE CASCADE,
  digest TEXT NOT NULL UNIQUE, expires_at REAL NOT NULL
);
CREATE TABLE access_requests (
  id TEXT PRIMARY KEY, room_id TEXT NOT NULL, username TEXT NOT NULL, uid INTEGER NOT NULL,
  reason TEXT NOT NULL, revision INTEGER NOT NULL, state TEXT NOT NULL,
  created_at REAL NOT NULL, expires_at REAL NOT NULL, resolved_at REAL
);
CREATE UNIQUE INDEX one_pending ON access_requests(room_id,username) WHERE state='pending';
CREATE INDEX pending_expiration ON access_requests(expires_at) WHERE state='pending';
CREATE INDEX requests_by_user ON access_requests(username,uid,created_at DESC);
CREATE TABLE notifications (
  id INTEGER PRIMARY KEY, username TEXT NOT NULL, event TEXT NOT NULL,
  target TEXT NOT NULL, created_at REAL NOT NULL, seen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX inbox ON notifications(username,seen,id DESC);
CREATE TABLE access_attempts (
  username TEXT PRIMARY KEY, since REAL NOT NULL, attempts INTEGER NOT NULL
);
PRAGMA user_version=3;
"""


def migrate_access(db: sqlite3.Connection, owner: Identity) -> None:
    # Publish schema 3 and the owner binding in the same transaction.
    with db:
        db.executescript(ACCESS_SCHEMA)
        db.execute("INSERT INTO installation VALUES(1,?,?)", (owner.username, owner.uid))


def check_owner(db: sqlite3.Connection, version: int, owner: Identity) -> None:
    if version >= 3:
        row = db.execute("SELECT owner,uid FROM installation").fetchone()
        if row is None:
            raise RoomsError("INVALID", "missing owner binding; restore the verified database backup")
        if tuple(row) != (owner.username, owner.uid):
            raise RoomsError("INVALID", "owner changed; transfer ownership explicitly before starting")
    if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='rooms'").fetchone()
            and db.execute("SELECT 1 FROM rooms WHERE owner<>? LIMIT 1", (owner.username,)).fetchone()):
        raise RoomsError("INVALID", "room owner differs from configuration")
