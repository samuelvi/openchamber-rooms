# OpenChamber Rooms · Web

Share an owner's OpenCode session with OpenChamber Web users. Each user keeps their own instance.

**Status:** prototype. Integration with a real OpenCode server and Linux multi-user testing remain pending for P0.

## Local development

For a containerized toolchain, run `make docker-build` to compile and package, or `make docker-test` to run backend tests. See [Docker build and test environment](docs/docker-build.md).

Local tests require Python 3.9+. Packaging requires Bun and the SDK pinned in `extension/package.json`. Production requires Python 3.12, separate Linux accounts, and OpenChamber Web with extensions enabled.

```bash
python3 -m unittest discover -s tests -v
python3 scripts/build.py
```

`dist/rooms-web.zip` contains the web extension. `dist/rooms-server.tar.gz` contains the server and `roomsctl`.

## Web installation

User and group names are configurable. Examples use `room1` for the owner account, `user1` and `user2` for collaborators, and `room-members` for the socket access group. These are illustrative Linux account names, not required names; `room1` is not a room ID.

1. Configure the server using [`docs/administration.md`](docs/administration.md).
2. Run as the configured owner (for example, `room1`):

   ```bash
   ./roomsctl check --config /etc/openchamber-rooms/rooms.json
   ./roomsctl serve --config /etc/openchamber-rooms/rooms.json
   ```

3. In each web instance, open **Settings → Extensions**, upload `rooms-web.zip`, and select **Allow and enable**.
4. In Rooms, the owner shares a session and invites collaborators (for example, `user1` and `user2`).

Invite only trusted people: they share the owner's session history and agent permissions. Edit specs through Rooms for cooperative locking to take effect.

## Validation limitations

- Real-environment P0 validation remains pending. The recorded P0 run lacked Linux and a test OpenCode server; see [historical evidence](docs/wip/p0-evidence.md).
- The real HTTP adapter requires an OpenCode URL and credential configured on the server; neither is sent to the browser.
- The local fallback supports running and testing contracts without external dependencies.
