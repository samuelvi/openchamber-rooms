from __future__ import annotations

import json
import os
import socket
import threading
from pathlib import Path

from .config import Config
from .errors import RoomsError, error_payload
from .identity import peer_identity
from .opencode import OpenCode
from .specs import Specs
from .storage import Store


class RoomsServer:
    def __init__(self, config: Config, adapter=None):
        self.config = config
        self.store = Store(config.database_path)
        self.specs = Specs(config.projects, self.store, config.specs_suffix)
        password = (
            config.opencode_password_file.read_text().strip()
            if config.opencode_password_file else None
        )
        self.opencode = adapter or OpenCode(config.opencode_url, password)

    def serve(self):
        self.config.socket_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self.config.socket_path.unlink()
        except FileNotFoundError:
            pass
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(self.config.socket_path))
        os.chmod(self.config.socket_path, 0o660)
        listener.listen(32)
        while True:
            connection, _ = listener.accept()
            threading.Thread(target=self._connection, args=(connection,), daemon=True).start()

    def _connection(self, connection):
        try:
            identity = peer_identity(connection)
            stream = connection.makefile("rwb")
            for line in stream:
                if len(line) > 2 * 1024 * 1024:
                    raise RoomsError("INVALID", "request exceeds 2 MiB")
                try:
                    request = json.loads(line)
                    result = self.dispatch(identity.username, request)
                    payload = {"ok": True, "data": result}
                except RoomsError as error:
                    payload = error_payload(error)
                except (ValueError, KeyError, TypeError) as error:
                    payload = error_payload(RoomsError("INVALID", str(error)))
                stream.write((json.dumps(payload) + "\n").encode())
                stream.flush()
        except Exception:
            pass
        finally:
            connection.close()

    def dispatch(self, actor: str, request: dict):
        if request.get("v") != 1 or not request.get("requestId") or not request.get("op"):
            raise RoomsError("INVALID", "v, requestId and op are required")
        op = request["op"]
        data = request.get("input") or {}
        if op == "me":
            return {"username": actor, "role": "owner" if actor == self.config.owner else "member"}
        if op == "rooms.list":
            return self.store.list_rooms(actor)
        if op == "projects.list":
            if actor != self.config.owner:
                raise RoomsError("FORBIDDEN", "only the configured owner can list projects")
            return [{"id": key} for key in sorted(self.config.projects)]
        if op == "rooms.share":
            if actor != self.config.owner:
                raise RoomsError("FORBIDDEN", "only the configured owner can share")
            project = str(data["projectId"])
            if project not in self.config.projects:
                raise RoomsError("NOT_FOUND", "project not found")
            session_id = str(data["sessionId"])
            self.opencode.session(session_id)
            return self.store.create_room(project, session_id, actor)
        if op == "rooms.get":
            return self.store.room(str(data["roomId"]), actor)
        if op == "rooms.invite":
            if str(data["username"]) not in self.config.members:
                raise RoomsError("FORBIDDEN", "user is not configured")
            return self.store.add_member(str(data["roomId"]), actor, str(data["username"]))
        if op == "rooms.revoke":
            return self.store.revoke(str(data["roomId"]), actor, str(data["username"]))
        if op == "rooms.close":
            return self.store.close_room(str(data["roomId"]), actor)
        if op == "chat.history":
            room = self.store.require_active(str(data["roomId"]), actor)
            history = self.opencode.messages(room["sessionId"])
            return {"room": room, "messages": history, "submissions": self.store.submissions(room["id"], actor)}
        if op == "chat.send":
            room = self.store.room(str(data["roomId"]), actor)
            submission = self.store.submission(room["id"], actor, str(data["nonce"]), str(data["text"]))
            if submission["state"] in {"accepted", "running", "completed"}:
                return submission
            if submission["state"] == "cancelled":
                raise RoomsError("INVALID", "submission was cancelled")
            self.store.transition(room["id"], actor, submission["nonce"], "dispatching")
            try:
                self.opencode.prompt(room["sessionId"], submission["message_id"], f"[{actor}] {submission['text']}")
                return self.store.transition(room["id"], actor, submission["nonce"], "accepted")
            except RoomsError:
                self.store.transition(room["id"], actor, submission["nonce"], "uncertain")
                raise
        if op in {"chat.confirm", "chat.cancel"}:
            state = "pending" if op.endswith("confirm") else "cancelled"
            return self.store.transition(str(data["roomId"]), actor, str(data["nonce"]), state)
        if op == "requests.list":
            room = self.store.require_active(str(data["roomId"]), actor)
            return self.opencode.permissions(room["sessionId"])
        if op == "requests.reply":
            room = self.store.require_active(str(data["roomId"]), actor)
            decision = str(data["decision"])
            if decision not in {"once", "reject"}:
                raise RoomsError("INVALID", "only once or reject are supported")
            self.opencode.permission_reply(room["sessionId"], str(data["requestId"]), decision)
            return {"resolved": True, "actor": actor}
        if op == "specs.list":
            room = self.store.require_active(str(data["roomId"]), actor)
            if room["projectId"] != str(data["projectId"]):
                raise RoomsError("FORBIDDEN", "project is not part of this room")
            return self.specs.list(str(data["projectId"]))
        if op == "specs.read":
            room = self.store.require_active(str(data["roomId"]), actor)
            if room["projectId"] != str(data["projectId"]):
                raise RoomsError("FORBIDDEN", "project is not part of this room")
            return self.specs.read(str(data["projectId"]), str(data["path"]))
        if op == "specs.acquire":
            room = self.store.room(str(data["roomId"]), actor)
            if room["projectId"] != str(data["projectId"]):
                raise RoomsError("FORBIDDEN", "project is not part of this room")
            return self.store.acquire_lease(
                str(data["projectId"]), str(data["path"]), str(data["roomId"]), actor
            )
        if op == "specs.renew":
            room = self.store.room(str(data["roomId"]), actor)
            if room["projectId"] != str(data["projectId"]):
                raise RoomsError("FORBIDDEN", "project is not part of this room")
            lease = self.store.get_lease(
                str(data["projectId"]), str(data["path"]), str(data["roomId"]),
                actor, str(data["token"])
            )
            return self.store.acquire_lease(
                str(data["projectId"]), str(data["path"]), str(data["roomId"]), actor
            ) | {"previousGeneration": lease["generation"]}
        if op == "specs.save":
            room = self.store.room(str(data["roomId"]), actor)
            if room["projectId"] != str(data["projectId"]):
                raise RoomsError("FORBIDDEN", "project is not part of this room")
            return self.specs.save(
                str(data["projectId"]), str(data["path"]), str(data["roomId"]), actor,
                str(data["token"]), int(data["generation"]), str(data["baseVersion"]),
                str(data["text"]),
            )
        if op == "specs.release":
            room = self.store.room(str(data["roomId"]), actor)
            if room["projectId"] != str(data["projectId"]):
                raise RoomsError("FORBIDDEN", "project is not part of this room")
            self.store.release_lease(
                str(data["projectId"]), str(data["path"]), str(data["roomId"]),
                actor, str(data["token"])
            )
            return {"released": True}
        raise RoomsError("INVALID", "unknown operation")
