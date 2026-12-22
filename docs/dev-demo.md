# Two-user development demo with Docker

Run two OpenChamber Web instances on one development machine. Both accounts start with access to **Sala de prueba**.
The extension is installed and enabled. No host accounts, real projects or API keys are needed.

## Requirements

Run the commands from the repository root with Docker Engine running, Docker Compose v2 with `up --wait`,
Make, Bash and `sha256sum` on the host. The first build needs internet access and disk space for Chromium,
Node, Python, OpenChamber Web and OpenCode. Use synthetic data only.

## Startup

```bash
make dev-demo-up
```

Wait for `Demo: Sala de prueba · A · Review A · room1 + user1` and two loopback URLs labelled `Owner` and `Member`.
The ports are assigned at startup. The [fixture](../docker/test/web/start.py) runs both accounts inside a single
Linux container. The [seed script](../docker/test/web/seed.py) connects to Rooms as `room1` to share the chat and
invite `user1`.

| Fixture | Initial value |
| --- | --- |
| Linux group | `room-members` |
| Owner | `room1`, first Web URL |
| Member | `user1`, second Web URL |
| Web password for both accounts | `rooms-demo` |
| Room | `Sala de prueba`, project `A`, chat `Review A` |
| Chat | `Native marker` followed by `Rooms test reply` |
| Editable spec | `Specs → note.md`, initially `Project A` |

## OpenChamber Web password

At **Unlock OpenChamber** (**Desbloquear OpenChamber**), enter **`rooms-demo`** for either URL. The URL selects
the account. The password stays the same after a reset, even when the ports change.

This password is public. Keep the demo on `127.0.0.1` and use synthetic data only. The separate `make test-web-up`
environment and the internal OpenCode servers still use generated passwords.

To check the URLs and passwords of the running container, including an older demo:

```bash
make dev-demo-access
```

Each password appears below its URL. An older demo keeps its generated passwords until the container is replaced.

## Sign-in and verification

Use separate browser profiles because both addresses use `127.0.0.1` and cookies can be shared across ports.

1. Sign in at `Owner` with `rooms-demo`. Open **Rooms → Sala de prueba → Members**.
   Expect `room1` as owner and `user1` as member.
2. Sign in at `Member` with `rooms-demo`. Open **Rooms → Sala de prueba → Chat**.
   The initial messages should already be visible. The member has no room management menu.
3. Send `Hello from the demo` as `user1`. In the owner's **Chat**, look for `[user1] Hello from the demo`
   and a new `Rooms test reply`. The local model returns fixed text. Use **Refresh** if needed.
4. As `user1`, open **Specs → note.md**, change the text, save and release the editor. Open the same file
   as `room1` and verify the change. The file lives inside the demo container.

## Shutdown and reset

The following command discards the demo container, chats and files:

```bash
make dev-demo-down
```

To reset the demo, run `make dev-demo-up` after shutdown and use the URLs printed at startup.
Running `make dev-demo-up` on an unchanged, running demo reuses the active room and restores a missing invitation.
It preserves a renamed room. If the room is closed, reopen it as the owner or reset the demo. Rebuilding after
source changes can replace the container and its contents.

The demo has its own Compose project per checkout. For an empty room list, use
[`make test-web-up`](docker-build.md#web-tests). The automated `make test-web` suite uses a separate disposable
project and leaves both manual environments alone.
