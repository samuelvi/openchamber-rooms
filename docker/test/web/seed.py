"""Share the demo projects' sessions over the extension's Unix socket."""
import json
import socket
from pathlib import Path

OWNER = Path("/home/room1")


def main():
    config = json.loads((OWNER / "rooms.json").read_text())
    session_a, _, session_b, _ = json.loads((OWNER / "sessions.json").read_text())
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(15)
        client.connect(config["socket_path"])
        with client.makefile("rb") as stream:
            def call(op, **data):
                request = {"v": 1, "requestId": f"demo-{op}", "op": op, "input": data}
                client.sendall(json.dumps(request).encode() + b"\n")
                reply = json.loads(stream.readline())
                if not reply["ok"]:
                    raise RuntimeError(f"{op}: {reply['error']['message']}")
                return reply["data"]

            for project, session, user in [("A", session_a, "user1"), ("B", session_b, "user2")]:
                room = call("rooms.share", projectId=project, sessionId=session, name=f"Sala {project}")
                if not any(member["username"] == user for member in room["members"]):
                    room = call("rooms.invite", roomId=room["id"], username=user)
                print(f"Demo: {room['name']} · {project} · {room['sessionTitle']} · room1 + {user}")


if __name__ == "__main__":
    main()
