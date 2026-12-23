"""Exercise transcript transfer between disposable OpenCode stores, entirely in memory."""

import secrets
import sys
from pathlib import Path

sys.path.insert(0, "/opt/rooms/server")
from rooms.opencode import OpenCode, conversation


def check_transfer(source: OpenCode, worker: OpenCode, target: Path, wait_for) -> None:
    directory = "/home/user3"
    session = source.request("POST", "/api/session", {
        "title": "Synthetic transfer check", "location": {"directory": directory},
    })["data"]["id"]
    source.prompt(session, "msg_" + secrets.token_hex(16), "Synthetic original")
    wait_for(lambda: any(m["type"] == "assistant" for m in source.messages(session)), "source response")
    before = conversation(source.messages(session))
    payload = source.request("GET", f"/api/experimental/session/{session}/export")["data"]
    imported = worker.request("POST", "/api/experimental/session/import", {
        "info": payload["info"], "messages": payload["messages"], "location": {"directory": str(target)},
    })["data"]
    copy = imported["id"]
    assert copy == session
    assert worker.session(copy)["location"]["directory"] == str(target)
    assert source.session(session)["location"]["directory"] == directory
    assert [item["role"] for item in before] == ["user", "assistant"]
    assert all(item["id"] for item in before)
    assert conversation(worker.messages(copy)) == before
    worker.prompt(copy, "msg_" + secrets.token_hex(16), "Synthetic continuation")
    wait_for(lambda: sum(m["type"] == "assistant" for m in worker.messages(copy)) >= 2, "imported reply")
    assert conversation(source.messages(session)) == before
    print(f"Transfer: id retained={session == copy}, visible history retained, worker reply independent")
