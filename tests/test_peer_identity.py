import json
import os
import pwd
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "server"))
from rooms.config import Config
from rooms.identity import peer_identity
from rooms.server import RoomsServer
from tests.test_rooms import FakeOpenCode


@unittest.skipUnless(os.geteuid() == 0 and hasattr(socket, "SO_PEERCRED"),
                     "run the isolated Docker UID test as root")
class PeerIdentityTests(unittest.TestCase):
    def test_owner_and_two_collaborators_share_one_session(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            root.chmod(0o711)
            path = root / "rooms.sock"
            config = Config(path, root / "rooms.db", "http://localhost", root / "opencode.password", "root",
                            ("daemon", "nobody"), {"main": root})
            upstream = FakeOpenCode()
            upstream.sessions["ses_a"]["location"] = {"directory": folder}
            server = RoomsServer(config, upstream)
            self.addCleanup(server.store.process_lock.close)
            self.addCleanup(server.store.db.close)
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(str(path))
                listener.listen()
                listener.settimeout(4)
                path.chmod(0o666)

                def call(name, op, **data):
                    frame = {"v": 1, "requestId": "test", "op": op, "input": data}
                    with subprocess.Popen(
                        [sys.executable, "-c",
                         ("import socket,sys; s=socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); "
                         "s.sendall(sys.stdin.buffer.readline()); print(s.makefile().readline())"), str(path)],
                        user=pwd.getpwnam(name).pw_uid, group=pwd.getpwnam(name).pw_gid, extra_groups=[],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                    ) as child:
                        connection, _ = listener.accept()
                        worker = threading.Thread(target=server._connection, args=(connection,))
                        worker.start()
                        try:
                            output, _ = child.communicate(json.dumps(frame) + "\n", timeout=4)
                        finally:
                            if child.poll() is None:
                                child.kill()
                            worker.join(4)
                        self.assertFalse(worker.is_alive())
                        self.assertEqual(child.returncode, 0)
                        return json.loads(output)

                room = call("root", "rooms.share", sessionId="ses_a", projectId="main")["data"]
                args = {"roomId": room["id"]}
                self.assertEqual(call("daemon", "rooms.get", actor="root", **args)["error"]["code"], "FORBIDDEN")
                for name in config.members:
                    self.assertTrue(call("root", "rooms.invite", username=name, **args)["ok"])
                    self.assertEqual(call(name, "rooms.list")["data"][0]["sessionId"], "ses_a")
                    sent = call(name, "chat.send", nonce=name, text="Hello", actor="root", **args)
                    self.assertEqual(sent["data"]["state"], "accepted")
                self.assertEqual([(sid, text) for sid, _, text in upstream.prompts],
                                 [("ses_a", "[daemon] Hello"), ("ses_a", "[nobody] Hello")])
                self.assertTrue(call("root", "rooms.revoke", username="daemon", **args)["ok"])
                self.assertEqual(call("daemon", "chat.history", **args)["error"]["code"], "FORBIDDEN")
                self.assertTrue(call("nobody", "chat.history", **args)["ok"])

    def test_distinct_unix_peers(self):
        names = ["root", "nobody"]
        with tempfile.TemporaryDirectory() as directory:
            os.chmod(directory, 0o755)
            path = str(Path(directory) / "identity.sock")
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(path)
                os.chmod(path, 0o666)
                listener.listen()
                listener.settimeout(3)
                identities = []
                for name in names:
                    uid = pwd.getpwnam(name).pw_uid
                    child = subprocess.Popen(
                        [sys.executable, "-c",
                         "import socket,sys; s=socket.socket(socket.AF_UNIX); s.connect(sys.argv[1]); s.recv(1)",
                         path], user=uid,
                    )
                    try:
                        connection, _ = listener.accept()
                        with connection:
                            identities.append(peer_identity(connection))
                            connection.sendall(b"x")
                        self.assertEqual(child.wait(timeout=3), 0)
                    finally:
                        if child.poll() is None:
                            child.kill()
                            child.wait()
                self.assertEqual([item.username for item in identities], names)
                self.assertNotEqual(identities[0].uid, identities[1].uid)
