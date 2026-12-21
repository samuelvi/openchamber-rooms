"""Unix peer authentication and bounded, newline-delimited v1 frames."""

import json
import logging
import os
import socket
import threading

from .errors import RoomsError, error_payload
from .identity import peer_identity

MAX_FRAME_MIB = 2
MAX_FRAME = MAX_FRAME_MIB * 1024 * 1024
MAX_CONNECTIONS = 32
CONNECTION_TIMEOUT_SECONDS = 15
PROBE_TIMEOUT_SECONDS = 1
logger = logging.getLogger(__name__)


def encode(payload: dict) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode()


def reply(line: bytes, actor: str, dispatch) -> bytes:
    try:
        if len(line) > MAX_FRAME or not line.endswith(b"\n"):
            raise RoomsError("INVALID", "invalid or oversized request frame")
        try:
            request = json.loads(line.decode("utf-8"))
        except (ValueError, RecursionError):
            raise RoomsError("INVALID", "invalid JSON") from None
        result = dispatch(actor, request)
        frame = encode({"ok": True, "data": result})
        if len(frame) > MAX_FRAME:
            raise RoomsError("INVALID", f"response exceeds {MAX_FRAME_MIB} MiB")
        return frame
    except RoomsError as error:
        return encode(error_payload(error))
    except Exception:
        logger.exception("Rooms request failed")
        return encode(error_payload(RoomsError("OFFLINE", "Rooms request failed")))


def handle_connection(connection: socket.socket, dispatch) -> None:
    with connection:
        connection.settimeout(CONNECTION_TIMEOUT_SECONDS)
        try:
            actor = peer_identity(connection).username
            with connection.makefile("rwb") as stream:
                while line := stream.readline(MAX_FRAME + 1):
                    stream.write(reply(line, actor, dispatch))
                    stream.flush()
                    if len(line) > MAX_FRAME:
                        break
        except (socket.timeout, ConnectionError):
            return
        except KeyError:
            connection.sendall(encode(error_payload(RoomsError("FORBIDDEN", "unknown peer"))))


def serve(path, handler) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_socket() and not path.is_symlink():
        with socket.socket(socket.AF_UNIX) as probe:
            probe.settimeout(PROBE_TIMEOUT_SECONDS)
            try:
                probe.connect(str(path))
            except ConnectionRefusedError:
                path.unlink()
            else:
                raise RoomsError("BUSY", "socket already in use")

    slots = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def run(connection):
        try:
            handler(connection)
        finally:
            slots.release()

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
        listener.bind(str(path))
        os.chmod(path, 0o660)
        listener.listen(MAX_CONNECTIONS)
        while True:
            slots.acquire()
            connection, _ = listener.accept()
            threading.Thread(target=run, args=(connection,), daemon=True).start()
