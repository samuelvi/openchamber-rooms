# P0 · feasibility evidence

**Date:** 2026-12-19

**Status:** partially blocked; not tested against real instances.

This is a historical record, not a description of the current editing environment. The original account names in recorded commands are retained for accuracy. Current examples use `room1` (formerly `tech`), `user1` (formerly `u1`), and `user2` (formerly `u2`); none of these names is required.

## Observed environment

| Component | Observation | Status |
|---|---|---|
| System | macOS Darwin arm64 | Not the required Linux environment |
| Python | 3.9.6 | Below the production requirement of 3.12 |
| Node | v22.23.1 | Available |
| Bun | 1.3.14 | Available |
| OpenChamber Web | Not installed in this checkout | Pending |
| OpenCode server | Not running or configured | Pending |
| UIDs for the original example accounts | Accounts did not exist in this environment | Pending |
| Linux `SO_PEERCRED` socket | Not tested here | Pending |

Observation commands (annotations translated):

```text
python3 --version        -> Python 3.9.6
node --version           -> v22.23.1
bun --version            -> 1.3.14
uname -a                 -> Darwin ... arm64
getent passwd tech u1 u2 -> no output
```

No secrets were requested and no real instance was modified.

After explicit authorization, only `@openchamber/sdk@2.11.0` was installed as an extension development dependency. The IIFE was generated with `bunx openchamber-guest-bundle`, and the SDK checker reported: `Package is ready to add in Settings → Extensions.` The SDK is not installed on the production server.

## Source contracts reviewed

- OpenChamber SDK 2.11.0: web extensions, `service`, sockets, classic JS packaging, and `serviceRequest`.
- OpenChamber: the `sessions.send` boundary is local to the extension service and is not used in the Rooms design.
- OpenCode 2.6.4: `POST /api/session/:sessionID/prompt` accepts an idempotent `id`; history is at `/message`, permissions at `/permission`, and SSE at `/api/event`.
- Rooms uses a private adapter to the OpenCode server. It does not use internal tokens, the OpenCode database, or the extension read proxy.

## Tests run

The simulated backend covers:

- identity derived from the server actor, not the request;
- ownership, membership, and revocation;
- shared and nonexistent sessions;
- logical idempotency through `nonce`;
- paths outside the root;
- Markdown leases and compare-and-swap saves;
- subsequent packaging through `scripts/build.py`.

Checks run:

```text
python3 -m unittest discover -s tests -v -> 4 tests OK
python3 -m py_compile ...                -> OK
node --check extension/service/main.js   -> OK
node --check extension/panel/main.js     -> OK
unzip -t dist/rooms-web.zip              -> OK
```

## P0 blockers

Authorized testing is still needed with:

1. Real OpenChamber Web and two remote web instances.
2. The owner's real OpenCode server, authenticated over loopback.
3. Linux users with distinct UIDs and a Unix socket.
4. Messages A(web), B(API), C(web), events, permissions, forms, and reconnection.
5. ZIP installation through the browser.

Do not mark P0 as passed until this matrix has been run. The current code supports further contract work and simulated tests; the adapter and SDK bridge must be validated before use with real data.
