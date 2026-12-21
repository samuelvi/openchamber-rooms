"""Prepare the development room through the same Unix socket as the extension."""
import json
import socket
from pathlib import Path

OWNER = Path("/home/room1")
NAME = "Sala de prueba"
MEMBER = "user1"


def main():
    config = json.loads((OWNER / "rooms.json").read_text())
    session_id = json.loads((OWNER / "sessions.json").read_text())[0]  # Review A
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

            room = call("rooms.share", projectId="A", sessionId=session_id, name=NAME)
            if not any(member["username"] == MEMBER for member in room["members"]):
                room = call("rooms.invite", roomId=room["id"], username=MEMBER)
            print(f"Demo: {room['name']} · A · {room['sessionTitle']} · room1 + {MEMBER}")


if __name__ == "__main__":
    main()
