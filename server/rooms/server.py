from __future__ import annotations

from pathlib import Path

from . import transport
from .config import Config
from .errors import RoomsError
from .opencode import OpenCode, conversation
from .specs import Specs
from .storage import Store

PROTOCOL_VERSION = 1
MAX_FIELD_CHARS = 256


def required(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_FIELD_CHARS or "\0" in value:
        raise RoomsError("INVALID", f"invalid or missing {key}")
    return value


def text_field(data: dict) -> str:
    text = data.get("text")
    if not isinstance(text, str):
        raise RoomsError("INVALID", "text must be a string")
    return text


class RoomsServer:
    def __init__(self, config: Config, adapter=None):
        self.config = config
        if adapter is None:
            password = config.opencode_password_file
            adapter = OpenCode(config.opencode_url, password.read_text().strip() if password else None)
        self.opencode = adapter
        self.store = Store(config.database_path)
        self.specs = Specs(config.projects, self.store, config.specs_suffix)

    def serve(self):
        transport.serve(self.config.socket_path, self._connection)

    def _connection(self, connection):
        transport.handle_connection(connection, self.dispatch)

    def dispatch(self, actor: str, request: dict):
        if not isinstance(request, dict) or type(request.get("v")) is not int or request["v"] != PROTOCOL_VERSION:
            raise RoomsError("INVALID", f"expected a v{PROTOCOL_VERSION} request")
        required(request, "requestId")
        op = required(request, "op")
        data = request.get("input", {})
        if not isinstance(data, dict):
            raise RoomsError("INVALID", "input must be an object")

        owner = actor == self.config.owner
        if op == "me":
            return {"username": actor, "role": "owner" if owner else "member"}
        if not owner and actor not in self.config.members:
            raise RoomsError("FORBIDDEN", "user is not configured")
        if op == "rooms.list":
            return self.store.list_rooms(actor)
        if op == "rooms.get":
            return self.store.room(required(data, "roomId"), actor)
        if op == "projects.list" or op.startswith("rooms."):
            if not owner:
                raise RoomsError("FORBIDDEN", "configured owner required")
            return self._manage(op, data)

        room = self.store.require_active(required(data, "roomId"), actor)
        if op.startswith("specs."):
            return self._spec(op, room, actor, data)
        if op.startswith("chat."):
            return self._chat(op, room, actor, data)
        return self._agent_request(op, room, actor, data)

    def _manage(self, op: str, data: dict):
        owner = self.config.owner
        if op == "projects.list":
            return [{"id": key} for key in sorted(self.config.projects)]
        if op == "rooms.share":
            project = required(data, "projectId")
            if project not in self.config.projects:
                raise RoomsError("NOT_FOUND", "project not found")
            session_id = required(data, "sessionId")
            session = self.opencode.session(session_id)
            directory = (session.get("location") or {}).get("directory")
            if not isinstance(directory, str) or not Path(directory).is_absolute():
                raise RoomsError("INVALID", "session has no local project directory")
            if not self.specs.root(project).is_relative_to(Path(directory).resolve()):
                raise RoomsError("FORBIDDEN", "spec root is outside the session directory")
            return self.store.create_room(project, session_id, owner)

        room_id = required(data, "roomId")
        if op == "rooms.invite":
            username = required(data, "username")
            if username not in self.config.members:
                raise RoomsError("FORBIDDEN", "user is not configured")
            return self.store.add_member(room_id, owner, username)
        if op == "rooms.revoke":
            return self.store.revoke(room_id, owner, required(data, "username"))
        if op == "rooms.close":
            return self.store.close_room(room_id, owner)
        if op == "rooms.reopen":
            return self.store.reopen_room(room_id, owner)
        raise RoomsError("INVALID", "unknown room operation")

    def _chat(self, op: str, room: dict, actor: str, data: dict):
        room_id, session_id = room["id"], room["sessionId"]
        if op == "chat.history":
            messages = conversation(self.opencode.messages(session_id))
            with self.store.lock:
                return {
                    "room": self.store.require_active(room_id, actor),
                    "messages": messages,
                    "submissions": self.store.submissions(room_id, actor),
                }

        nonce = required(data, "nonce")
        if op == "chat.cancel":
            return self.store.transition(room_id, actor, nonce, "cancelled")
        if op == "chat.confirm":
            submission = self.store.submission_by_nonce(room_id, actor, nonce)
            if submission["actor"] != actor:
                raise RoomsError("FORBIDDEN", "only the author can confirm")
            if submission["state"] != "uncertain":
                return submission
            if not self.opencode.reconcile(session_id, submission["message_id"]):
                raise RoomsError("INVALID", "delivery remains uncertain; no automatic resend")
            return self.store.transition(room_id, actor, nonce, "accepted")
        if op == "chat.send":
            return self._send(room_id, session_id, actor, nonce, text_field(data))
        raise RoomsError("INVALID", "unknown chat operation")

    def _send(self, room_id: str, session_id: str, actor: str, nonce: str, text: str) -> dict:
        # Claim the nonce under the lock, then let other clients proceed during the upstream call.
        with self.store.lock:
            submission = self.store.submission(room_id, actor, nonce, text)
            if submission["state"] == "cancelled":
                raise RoomsError("INVALID", "submission was cancelled")
            if submission["state"] != "pending":
                return submission
            self.store.transition(room_id, actor, nonce, "dispatching")
        try:
            self.opencode.prompt(session_id, submission["message_id"], f"[{actor}] {submission['text']}")
        except Exception:
            self.store.finish_dispatch(room_id, nonce, "uncertain")
            raise
        self.store.finish_dispatch(room_id, nonce, "accepted")
        return self.store.submission_by_nonce(room_id, actor, nonce)

    def _agent_request(self, op: str, room: dict, actor: str, data: dict):
        session_id = room["sessionId"]
        if op in {"forms.list", "requests.list"}:
            fetch = self.opencode.forms if op == "forms.list" else self.opencode.permissions
            items = fetch(session_id)
            self.store.require_active(room["id"], actor)
            return items
        if op == "forms.reply":
            if not isinstance(data.get("answer"), dict):
                raise RoomsError("INVALID", "answer must be an object")
            self.opencode.form_reply(session_id, required(data, "formId"), data["answer"])
            return {"resolved": True}
        if op == "requests.reply":
            decision = required(data, "decision")
            if decision not in {"once", "reject"}:
                raise RoomsError("INVALID", "only once or reject are supported")
            self.opencode.permission_reply(session_id, required(data, "requestId"), decision)
            return {"resolved": True, "actor": actor}
        raise RoomsError("INVALID", "unknown operation")

    def _spec(self, op: str, room: dict, actor: str, data: dict):
        project, room_id = room["projectId"], room["id"]
        if project != required(data, "projectId"):
            raise RoomsError("FORBIDDEN", "project is not part of this room")
        if op == "specs.list":
            specs = self.specs.list(project)
            self.store.require_active(room_id, actor)
            return specs
        path = required(data, "path")
        if op == "specs.read":
            spec = self.specs.read(project, path)
            self.store.require_active(room_id, actor)
            return spec
        if op == "specs.save":
            generation = data.get("generation")
            if type(generation) is not int:
                raise RoomsError("INVALID", "generation must be an integer")
            return self.specs.save(project, path, room_id, actor, required(data, "token"),
                                   generation, required(data, "baseVersion"), text_field(data))
        _, name = self.specs.path(project, path)
        if op == "specs.acquire":
            return self.store.acquire_lease(project, name, room_id, actor)
        token = required(data, "token")
        if op == "specs.renew":
            return self.store.renew_lease(project, name, room_id, actor, token)
        if op == "specs.release":
            self.store.release_lease(project, name, room_id, actor, token)
            return {"released": True}
        raise RoomsError("INVALID", "unknown spec operation")
