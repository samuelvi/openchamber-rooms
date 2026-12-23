import hashlib
import threading
from pathlib import Path

from . import identity, transport
from .access import Access, required
from .access_requests import AccessRequests
from .config import Config, check_agents
from .errors import RoomsError
from .files import ProjectFiles
from .opencode import OpenCode, conversation
from .specs import Specs
from .storage import ACCEPTED, CANCELLED, UNCERTAIN, Store

PROTOCOL_VERSION = 1
MAX_ROOM_NAME = 100


def room_name(data: dict) -> str:
    name = required(data, "name").strip()
    if len(name) > MAX_ROOM_NAME or not name.isprintable():
        raise RoomsError("INVALID", f"Room names must contain 1–{MAX_ROOM_NAME} printable characters.")
    return name


def session_title(session: dict) -> str:
    title = session.get("title")
    if isinstance(title, str):
        title = " ".join(title.split())[:MAX_ROOM_NAME]
        if title and title.isprintable():
            return title
    return session["id"][:MAX_ROOM_NAME]


def text_field(data: dict) -> str:
    text = data.get("text")
    if not isinstance(text, str):
        raise RoomsError("INVALID", "text must be a string")
    return text


class RoomsServer:
    def __init__(self, config: Config):
        self.config = config
        problems = check_agents(config)
        if problems:
            raise RoomsError("INVALID", "; ".join(problems))
        bindings = None
        if config.agents:
            self.agents = {
                key: OpenCode(agent.socket_path, agent.password_file.read_text(encoding="utf-8"))
                for key, agent in config.agents.items()
            }
            bindings = {
                key: (str(config.session_directories[key]), str(config.projects[key]), str(agent.socket_path))
                for key, agent in config.agents.items()
            }
        else:
            password_file = config.opencode_password_file
            password = password_file.read_text(encoding="utf-8") if password_file is not None else None
            self.agents = dict.fromkeys(config.projects, OpenCode(config.opencode_url, password))
        self.files = ProjectFiles(config.session_directories)
        self.owner = identity.Identity(identity.lookup(config.owner).pw_uid, config.owner)
        self.store = Store(config.database_path, self.owner, bindings)
        self.access = Access(config, self.store, self.owner)
        self.requests = AccessRequests(self.access)
        self.specs = Specs(config.projects, self.store, config.specs_suffix)

    def _prepare_workspaces(self) -> None:
        # Native OpenCode requires an existing working directory. No project data is mounted here.
        base = self.config.socket_path.parent / "shared"
        base.mkdir(mode=0o711, parents=True, exist_ok=True)
        if base.is_symlink() or base.stat().st_mode & 0o022:
            raise RoomsError("INVALID", "unsafe shared directory")
        base.chmod(0o711)
        for item in self._projects(self.config.owner):
            path = base / item["handle"]
            path.mkdir(mode=0o555, exist_ok=True)
            if path.is_symlink() or not path.is_dir() or any(path.iterdir()):
                raise RoomsError("INVALID", "shared workspace must be an empty directory")
            path.chmod(0o555)

    def serve(self) -> None:
        if not self.config.agents:
            transport.serve(self.config.socket_path, self._connection)
            return
        self._prepare_workspaces()
        stop = threading.Event()
        monitor = threading.Thread(target=self.access.monitor, args=(stop,), daemon=True)
        monitor.start()
        try:
            transport.serve(self.config.socket_path, self._connection)
        finally:
            stop.set()
            monitor.join()

    def _connection(self, connection):
        transport.handle_connection(connection, self.dispatch)

    def _assigned(self, actor: str) -> set[str]:
        if actor == self.config.owner:
            return set(self.config.projects)
        return self.store.assigned_projects(actor)

    def _projects(self, actor: str) -> list[dict]:
        return [{"id": key, "label": self.config.labels.get(key, key),
                 "handle": hashlib.sha256(key.encode()).hexdigest()} for key in sorted(self._assigned(actor))]

    def _authorize_project(self, actor: str, project: str):
        if project not in self._assigned(actor):
            raise RoomsError("FORBIDDEN", "no active room for this project")

    def dispatch(self, peer: identity.Identity, request: dict):
        if not isinstance(request, dict) or type(request.get("v")) is not int or request["v"] != PROTOCOL_VERSION:
            raise RoomsError("INVALID", f"expected a v{PROTOCOL_VERSION} request")
        required(request, "requestId")
        op = required(request, "op")
        data = request.get("input", {})
        if not isinstance(data, dict):
            raise RoomsError("INVALID", "input must be an object")

        if op.startswith(("accessRequests.", "accessCodes.")):
            return self.requests.dispatch(peer, op, data)
        actor = peer.username
        owner = self.access.authorize(peer)
        if op == "me":
            return self.access.describe(actor, owner)
        if op == "rooms.leave":
            room_id = required(data, "roomId")
            self.store.leave(room_id, actor)
            return {"left": room_id}
        if op.startswith("notifications."):
            return self.access.activity(actor, op, data)
        if op.startswith("users.") or op == "audit.list":
            if not owner:
                raise RoomsError("FORBIDDEN", "configured owner required")
            if op == "audit.list":
                return self.access.activity(actor, op, data)
            return self.access.users(op, data)
        if op == "rooms.list":
            return self.store.list_rooms(actor)
        if op == "rooms.get":
            return self.store.room(required(data, "roomId"), actor)
        if op == "projects.list":
            return self._projects(actor)
        if op in {"files.list", "files.stat", "files.read"}:
            project = required(data, "projectId")
            self._authorize_project(actor, project)
            result = self.files.request(op, project, data.get("path", ""))
            self.access.authorize(peer)
            self._authorize_project(actor, project)
            return result
        if op == "sessions.list" or op.startswith("rooms."):
            if not owner:
                raise RoomsError("FORBIDDEN", "configured owner required")
            return self._manage(op, data)

        project_id = required(data, "projectId") if "projectId" in data else None
        session_id = required(data, "sessionId") if "sessionId" in data else None
        room = self.store.require_active(required(data, "roomId"), actor, project_id, session_id)
        if len(room["projects"]) > 1 and project_id is None:
            raise RoomsError("INVALID", "choose a project in this room")
        if op.startswith("specs."):
            return self._spec(op, room, peer, data)
        if op.startswith("requests.") and not owner:
            if op == "requests.list":
                return []
            raise RoomsError("FORBIDDEN", "only the owner can decide agent permissions")
        project = room["projectId"]
        if project not in self.agents:
            raise RoomsError("FORBIDDEN", "project has no configured agent")
        agent = self.agents[project]
        if self.config.agents:
            session = agent.session(room["sessionId"])
            if not self._eligible(project, session):
                raise RoomsError("FORBIDDEN", "session is outside this project")
            self.access.authorize(peer)
            self.store.require_active(room["id"], actor, project, room["sessionId"])
        if op.startswith("chat."):
            return self._chat(agent, op, room, peer, data)
        return self._agent_request(agent, op, room, peer, data)

    def _eligible(self, project: str, session: dict) -> bool:
        location = session.get("location") or {}
        directory = location.get("directory")
        if not isinstance(directory, str) or not Path(directory).is_absolute():
            return False
        root = Path(directory) if self.config.agents else Path(directory).resolve()
        expected = self.config.session_directories.get(project)
        return (not session.get("parentID") and not location.get("workspaceID")
                and (session.get("time") or {}).get("archived") is None
                and (expected is None or root == expected)
                and self.specs.root(project).is_relative_to(root))

    def _list_sessions(self, project: str) -> list[dict]:
        directory = self.config.session_directories.get(project)
        if not directory:
            raise RoomsError("INVALID", "Configure the project directory or use Share in Rooms on a chat.")
        return [
            {"id": item["id"], "title": session_title(item)}
            for item in self.agents[project].sessions(str(directory))
            if isinstance(item.get("id"), str) and self._eligible(project, item)
        ]

    def _share(self, project: str, data: dict, *, attach: bool = False) -> dict:
        session_id = required(data, "sessionId")
        try:
            session = self.agents[project].session(session_id)
        except RoomsError as error:
            if not self.config.agents or error.code != "NOT_FOUND":
                raise
            raise RoomsError("NOT_FOUND", "Choose an active top-level chat in this project.") from None
        if not self._eligible(project, session):
            raise RoomsError("FORBIDDEN", "Choose an active top-level chat in this project.")
        title = session_title(session)
        if attach:
            return self.store.change_project(required(data, "roomId"), self.config.owner,
                                             data.get("revision", 0), project, session_id, title)
        name = room_name(data) if "name" in data else title
        return self.store.create_room(project, session_id, self.config.owner, name, title)

    def _manage(self, op: str, data: dict):
        owner = self.config.owner
        if op in {"rooms.share", "sessions.list", "rooms.addProject", "rooms.removeProject"}:
            project = required(data, "projectId")
            if project not in self.config.projects:
                raise RoomsError("NOT_FOUND", "project not found")
            if op == "sessions.list":
                sessions = self._list_sessions(project)
                if data.get("unshared") is True:
                    used = {p["sessionId"] for r in self.store.list_rooms(owner) for p in r["projects"]}
                    return [item for item in sessions if item["id"] not in used]
                return sessions
            if op == "rooms.removeProject":
                return self.store.change_project(required(data, "roomId"), owner, data.get("revision", 0), project)
            return self._share(project, data, attach=op == "rooms.addProject")

        room_id = required(data, "roomId")
        if op == "rooms.update":
            return self.store.rename_room(room_id, owner, data.get("revision", 0), room_name(data))
        if op == "rooms.delete":
            return self.store.delete_room(room_id, owner, data.get("revision", 0))
        if op == "rooms.invite":
            return self.access.invite(data)
        if op == "rooms.revoke":
            return self.store.revoke(room_id, owner, required(data, "username"))
        if op == "rooms.close":
            return self.store.close_room(room_id, owner)
        if op == "rooms.reopen":
            return self.store.reopen_room(room_id, owner)
        raise RoomsError("INVALID", "unknown room operation")

    def _chat(self, agent: OpenCode, op: str, room: dict, peer: identity.Identity, data: dict):
        actor = peer.username
        room_id, session_id = room["id"], room["sessionId"]
        if op == "chat.history":
            messages = conversation(agent.messages(session_id))
            # Membership may have changed while waiting for OpenCode.
            self.access.authorize(peer)
            room, submissions = self.store.room_and_submissions(room_id, actor, session_id)
            return {"room": room, "messages": messages, "submissions": submissions}

        nonce = required(data, "nonce")
        if op == "chat.cancel":
            return self.store.transition(room_id, actor, nonce, CANCELLED, session_id)
        if op == "chat.confirm":
            submission = self.store.submission_by_nonce(room_id, actor, nonce, session_id)
            if submission["actor"] != actor:
                raise RoomsError("FORBIDDEN", "only the author can confirm")
            if submission["state"] != UNCERTAIN:
                return submission
            if not agent.reconcile(session_id, submission["message_id"]):
                raise RoomsError("INVALID", "delivery remains uncertain; no automatic resend")
            self.access.authorize(peer)
            return self.store.transition(room_id, actor, nonce, ACCEPTED, session_id)
        if op == "chat.send":
            return self._send(agent, room_id, session_id, peer, nonce, text_field(data))
        raise RoomsError("INVALID", "unknown chat operation")

    def _send(self, agent: OpenCode, room_id: str, session_id: str, peer: identity.Identity,
              nonce: str, text: str) -> dict:
        actor = peer.username
        submission, claimed = self.store.claim_submission(room_id, actor, nonce, text, session_id)
        if not claimed:
            return submission
        try:
            agent.prompt(session_id, submission["message_id"], f"[{actor}] {submission['text']}")
        except Exception:
            self.store.finish_dispatch(room_id, nonce, UNCERTAIN)
            raise
        self.store.finish_dispatch(room_id, nonce, ACCEPTED)
        self.access.authorize(peer)
        return self.store.submission_by_nonce(room_id, actor, nonce, session_id)

    def _agent_request(self, agent: OpenCode, op: str, room: dict, peer: identity.Identity, data: dict):
        actor = peer.username
        session_id = room["sessionId"]
        if op in {"forms.list", "requests.list"}:
            fetch = agent.forms if op == "forms.list" else agent.permissions
            items = fetch(session_id)
            self.access.authorize(peer)
            self.store.require_active(room["id"], actor, room["projectId"], session_id)
            return items
        if op == "forms.reply":
            if not isinstance(data.get("answer"), dict):
                raise RoomsError("INVALID", "answer must be an object")
            agent.form_reply(session_id, required(data, "formId"), data["answer"])
            return {"resolved": True}
        if op == "requests.reply":
            decision = required(data, "decision")
            if decision not in {"once", "reject"}:
                raise RoomsError("INVALID", "only once or reject are supported")
            agent.permission_reply(session_id, required(data, "requestId"), decision)
            return {"resolved": True, "actor": actor}
        raise RoomsError("INVALID", "unknown operation")

    def _spec(self, op: str, room: dict, peer: identity.Identity, data: dict):
        actor = peer.username
        project, room_id = room["projectId"], room["id"]
        if project != required(data, "projectId"):
            raise RoomsError("FORBIDDEN", "project is not part of this room")
        if op in {"specs.list", "specs.read"}:
            result = (self.specs.list(project) if op == "specs.list"
                      else self.specs.read(project, required(data, "path")))
            self.access.authorize(peer)
            self.store.require_active(room_id, actor, project, room["sessionId"])
            return result
        path = required(data, "path")
        if op == "specs.save":
            generation = data.get("generation")
            if type(generation) is not int:
                raise RoomsError("INVALID", "generation must be an integer")
            return self.specs.save(project, path, room_id, actor, required(data, "token"),
                                   generation, required(data, "baseVersion"), text_field(data))
        name = self.specs.path(project, path).name
        if op == "specs.acquire":
            return self.store.acquire_lease(project, name, room_id, actor)
        token = required(data, "token")
        if op == "specs.renew":
            return self.store.renew_lease(project, name, room_id, actor, token)
        if op == "specs.release":
            self.store.release_lease(project, name, room_id, actor, token)
            return {"released": True}
        raise RoomsError("INVALID", "unknown spec operation")
