"""OpenChamber extension service entrypoint.

The host starts this process with OPENCHAMBER_SERVICE_SOCKETS and a bearer token.
The production bridge is intentionally kept small: the extension panel asks the
host to proxy JSON requests to this service; this service connects to Rooms'
Unix socket and never exposes it to the browser.
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path


def main():
    sockets = json.loads(os.environ["OPENCHAMBER_SERVICE_SOCKETS"])
    path = sockets["rooms"]
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.connect(path)
    # The OpenChamber service HTTP listener is supplied by the extension build.
    # This entrypoint is a placeholder until the host SDK bridge is exercised in P0.
    listener.close()


if __name__ == "__main__":
    main()
