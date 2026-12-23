import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))

from rooms.errors import RoomsError
from rooms.identity import Identity
from rooms.opencode import OpenCode
from rooms.storage import SCHEMA, Store
from tests.test_rooms import RoomsTestCase


class ManagementTests(RoomsTestCase):
    def test_newer_database_is_rejected_without_writes_or_retained_lock(self):
        path = self.server.config.database_path.with_name("future.db")
        db = sqlite3.connect(path)
        try:
            db.execute("PRAGMA user_version=4")
        finally:
            db.close()
        original = path.read_bytes()
        try:
            Store(path, self.server.owner)
        except RoomsError as first:
            self.assertEqual(first.code, "INVALID")
            self.assertEqual(path.read_bytes(), original)
            # Retry while the traceback still references the failed constructor.
            with self.assertRaises(RoomsError) as error:
                Store(path, self.server.owner)
            self.assertEqual(error.exception.code, "INVALID")
            self.assertEqual(path.read_bytes(), original)
        else:
            self.fail("opened a database from a newer server")

    def test_owner_binding_survives_restart_and_transfer_withdraws_grants(self):
        path = self.server.config.database_path.with_name("installation.db")
        owner = Identity(1060, "lead")
        next_owner = Identity(1090, "successor")
        store = Store(path, owner=owner)
        room = store.create_room("a", "s", owner.username, "name", "title")
        with store.lock, store.db:
            store.grant(room["id"], "lead", "guest", "room.invite")
        store.db.close()
        store.process_lock.close()
        for invalid in [next_owner, Identity(1010, "lead")]:
            with self.assertRaisesRegex(RoomsError, "owner changed"):
                Store(path, owner=invalid)
        store = Store(path, owner=owner)
        store.transfer_owner(owner, next_owner)
        store.db.close()
        store.process_lock.close()
        store = Store(path, owner=next_owner)
        self.addCleanup(store.process_lock.close)
        self.addCleanup(store.db.close)
        self.assertEqual(store.list_rooms("guest"), [])
        self.assertEqual(store.list_rooms("lead"), [])
        self.assertEqual(store.require_owner(room["id"], "successor")["sessionId"], "s")
        self.assertTrue(store.db.execute("SELECT 1 FROM audit WHERE action='owner.transfer'").fetchone())

    def test_existing_database_migrates_once_without_opencode(self):
        path = self.server.config.database_path.with_name("old.db")
        db = sqlite3.connect(path)
        db.executescript(SCHEMA)
        db.execute("INSERT INTO rooms VALUES ('r', 'main', 'ses_a', 'room1', 'closed', 1)")
        db.execute("INSERT INTO members VALUES ('r', 'room1', 'owner', 1, 1)")
        db.commit()
        db.close()
        for _ in range(2):
            store = Store(path, self.server.owner)
            try:
                room = store.room("r", "room1")
                self.assertEqual(room["name"], "main · ses_a")
                self.assertEqual(room["revision"], 1)
                self.assertEqual(room["state"], "closed")
                self.assertEqual(room["members"], [{"username": "room1", "role": "owner"}])
            finally:
                store.db.close()
                store.process_lock.close()

    def test_schema_two_migration_commits_the_owner_and_keeps_project_chats(self):
        path = self.server.config.database_path.with_name("isolated.db")
        db = sqlite3.connect(path)
        db.executescript(SCHEMA)
        db.executescript("""
            ALTER TABLE rooms ADD COLUMN name TEXT NOT NULL DEFAULT '';
            ALTER TABLE rooms ADD COLUMN session_title TEXT NOT NULL DEFAULT '';
            ALTER TABLE rooms ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
            ALTER TABLE submissions ADD COLUMN session_id TEXT NOT NULL DEFAULT '';
            INSERT INTO rooms VALUES ('r', 'a', 's', 'room1', 'active', 1, 'Team', 'First', 4);
            INSERT INTO members VALUES ('r', 'room1', 'owner', 1, 1), ('r', 'user1', 'member', 1, 2);
            INSERT INTO additional_projects VALUES ('r', 'b', 's2', 'Second');
            INSERT INTO submissions VALUES ('r', 'n', 'user1', 'msg', 'text', 'accepted', 1, 1, 's2');
            INSERT INTO project_bindings VALUES ('a','/a','/a/specs','/a.sock'), ('b','/b','/b/specs','/b.sock');
            PRAGMA user_version=2;
        """)
        db.close()
        bindings = {key: (f"/{key}", f"/{key}/specs", f"/{key}.sock") for key in ("a", "b")}
        # Fail the parameter binding after schema creation, then retry with a valid identity.
        with self.assertRaises(OverflowError):
            Store(path, Identity(2**64, "room1"), bindings)
        store = Store(path, self.server.owner, bindings)
        try:
            room, sends = store.room_and_submissions("r", "user1", "s2")
            self.assertEqual((room["name"], room["revision"], room["sessionTitle"]), ("Team", 4, "Second"))
            self.assertEqual([p["sessionId"] for p in room["projects"]], ["s", "s2"])
            self.assertEqual(sends[0]["message_id"], "msg")
            self.assertEqual(store.db.execute("PRAGMA user_version").fetchone()[0], 3)
            with store.db:
                store.db.execute("DELETE FROM installation")
        finally:
            store.db.close()
            store.process_lock.close()
        with self.assertRaisesRegex(RoomsError, "missing owner binding"):
            Store(path, self.server.owner, bindings)

    def test_update_is_scoped_and_versioned(self):
        room = self.share_room("user1")
        args = {"roomId": room["id"], "revision": room["revision"]}
        for op in ("rooms.update", "rooms.delete", "sessions.list", "rooms.revoke"):
            with self.subTest(op=op), self.assertRaises(RoomsError) as error:
                self.call("user1", op, **args, name="New", projectId="main")
            self.assertEqual(error.exception.code, "FORBIDDEN")
        for name in ("", "  ", "x" * 101, "line\nbreak", None):
            with self.subTest(name=name), self.assertRaises(RoomsError):
                self.call("room1", "rooms.update", **args, name=name)
        changed = self.call("room1", "rooms.update", **args, name=" New ", projectId="other", sessionId="other")
        self.assertEqual(changed, {**room, "name": "New", "revision": room["revision"] + 1})
        for op in ("rooms.update", "rooms.delete"):
            with self.assertRaises(RoomsError) as stale:
                self.call("room1", op, **args, name="Old")
            self.assertEqual(stale.exception.code, "STALE_VERSION")
        self.assertEqual(self.share_room(), changed)
        with self.assertRaises(RoomsError):
            self.call("room1", "rooms.revoke", roomId=room["id"], username="room1")

    def test_version_one_submission_stays_in_its_original_chat(self):
        path = self.server.config.database_path.with_name("previous.db")
        db = sqlite3.connect(path)
        db.executescript(SCHEMA)
        db.executescript("""
            ALTER TABLE rooms ADD COLUMN name TEXT NOT NULL DEFAULT 'Test';
            ALTER TABLE rooms ADD COLUMN session_title TEXT NOT NULL DEFAULT 'Original';
            ALTER TABLE rooms ADD COLUMN revision INTEGER NOT NULL DEFAULT 1;
            INSERT INTO rooms VALUES ('r', 'main', 's', 'room1', 'active', 1, 'Test', 'Original', 1);
            INSERT INTO members VALUES ('r', 'room1', 'owner', 1, 1);
            INSERT INTO submissions VALUES ('r', 'n', 'room1', 'msg', 'text', 'accepted', 1, 1);
            PRAGMA user_version=1;
        """)
        db.close()
        store = Store(path, self.server.owner)
        self.addCleanup(store.process_lock.close)
        self.addCleanup(store.db.close)
        store.change_project("r", "room1", 1, "other", "s2", "Second")
        self.assertEqual(store.room_and_submissions("r", "room1", "s")[1][0]["nonce"], "n")
        self.assertEqual(store.room_and_submissions("r", "room1", "s2")[1], [])

    def test_delete_waits_for_dispatch_and_removes_only_local_data(self):
        room = self.share_room("user1")
        store = self.server.store
        args = {"roomId": room["id"], "revision": room["revision"]}
        spec = {"roomId": room["id"], "projectId": "main", "path": "one.md"}
        lease = self.call("user1", "specs.acquire", **spec)
        store.claim_submission(room["id"], "user1", "n", "test")
        with self.assertRaises(RoomsError) as busy:
            self.call("room1", "rooms.delete", **args)
        self.assertEqual(busy.exception.code, "BUSY")
        store.finish_dispatch(room["id"], "n", "accepted")
        with patch.object(store, "_audit", side_effect=RuntimeError), self.assertRaises(RuntimeError):
            self.call("room1", "rooms.delete", **args)
        self.assertEqual(store.room(room["id"], "room1"), room)
        self.assertEqual(store.submission_by_nonce(room["id"], "user1", "n")["text"], "test")
        self.assertEqual(self.call("room1", "rooms.delete", **args), {"deleted": room["id"]})
        for table in ["rooms", "members", "leases", "submissions"]:
            self.assertEqual(store.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
        self.assertTrue(store.db.execute("SELECT 1 FROM audit WHERE action='room.delete'").fetchone())
        for op in ["rooms.get", "rooms.reopen", "chat.history", "chat.send", "specs.save", "specs.renew"]:
            for actor in ["user1", "room1"]:
                with self.subTest(op=op, actor=actor), self.assertRaises(RoomsError):
                    self.call(actor, op, **spec, **lease)
        new = self.share_room()
        self.assertNotEqual(new["id"], room["id"])
        self.assertEqual(new["members"], [{"username": "room1", "role": "owner"}])
        self.assertEqual((self.server.config.projects["main"] / "one.md").read_text(), "# One\n")
        closed = self.call("room1", "rooms.close", roomId=new["id"])
        self.call("room1", "rooms.delete", roomId=new["id"], revision=closed["revision"])

    def test_selector_uses_exact_directory_and_rechecks_at_share(self):
        root = self.server.config.projects["main"].resolve()
        adapter = self.upstream
        session = adapter.by_id["ses_a"]
        invalid: list[dict] = [{"location": {"directory": str(root.parent)}}, {"time": {"archived": 1}},
                   {"parentID": "ses_parent"}, {"location": {"directory": str(root), "workspaceID": "w"}}]
        for extra in invalid:
            adapter.by_id["ses_b"] = {**session, **extra, "id": "ses_b"}
            with patch.object(adapter, "sessions", wraps=adapter.sessions) as listing:
                self.assertEqual(self.call("room1", "sessions.list", projectId="main", directory="/"),
                                 [{"id": "ses_a", "title": "Synthetic"}])
                listing.assert_called_once_with(str(root))
            with self.assertRaises(RoomsError):
                self.call("room1", "rooms.share", sessionId="ses_b", projectId="main")

    def test_adapter_follows_only_upstream_cursors(self):
        adapter = OpenCode("http://localhost", "test")
        pages = [{"data": [{"id": "one"}], "cursor": {"next": "a+b"}}, {"data": [{"id": "two"}]}]
        with patch.object(adapter, "request", side_effect=pages) as request:
            self.assertEqual(list(adapter.sessions("/test A")), [{"id": "one"}, {"id": "two"}])
        query = parse_qs(urlsplit(request.call_args_list[0].args[1]).query)
        self.assertEqual(query["directory"], ["/test A"])
        self.assertEqual(request.call_args.args[1], "/api/session?cursor=a%2Bb")
