# OpenChamber Rooms · Web

Share an owner's OpenCode session with OpenChamber Web users. Each user keeps their own instance.

**Status:** prototype. A two-user Docker test covers chat and spec editing with synthetic data. Checks through
the managed OpenChamber proxy covered read access.

## Documentation

- [Two-user Docker demo](docs/dev-demo.md) — start a ready-to-use room with an owner and an invited member.
- [Docker build and test environment](docs/docker-build.md) — build packages, run tests and publish a release.
- [Administration](docs/administration.md) — configure accounts, install the service and upgrade or roll back.
- [Validation status](docs/validation.md) — check tested versions, coverage and remaining integration checks.
- [Security policy](SECURITY.md) — understand the trust model and report issues privately.
- [Example configuration](config.example.json) and [Rooms API contract](contracts/v1.json).

## Sharing through rooms

OpenChamber Rooms uses the familiar chat-room model: a room brings an owner and invited members together around one
existing OpenCode session. Creating a room keeps the conversation in its original session. Each
participant uses their own OpenChamber Web instance to access the same shared conversation.

The owner controls membership. Members collaborate with the owner's agent and its permissions, so rooms are intended for
trusted collaborators. A room is not a separate filesystem or an isolated agent environment.

Open **Rooms → + Create room**, select the project and chat, check the suggested name and choose **Create room**.
Alternatively, open a chat's **Export → Share in Rooms** action to preselect that chat.
Use **Members** to invite or remove a configured account. The **•••** menu lets the owner edit the room name, close
or reopen a room, or permanently delete it. Deletion leaves the original conversation and project files intact.
Members open Rooms in their own instances to see the shared chat. The service uses the Linux account behind each
connection; separate browser logins running under one Linux account do not count as separate identities.

A room also references a configured project whose Markdown specs can be opened and edited in the panel. Editing uses
cooperative reservations and version checks. External editors and agent writes do not participate in this locking.

## Releases

Download the three files from the same [GitHub release](https://github.com/samuelvi/openchamber-rooms/releases).
The web extension is `rooms-web.zip`. The server archive `rooms-server.tar.gz` includes `roomsctl` and
[OpenRC and systemd service files](docs/administration.md#checking-and-starting).
Verify both archives in the download directory before installing them.

```bash
sha256sum --check SHA256SUMS
```

Pushing a new `vMAJOR.MINOR.PATCH` tag triggers the [release workflow](.github/workflows/release.yml).
GitHub Actions tests the tagged code, builds the packages and publishes them with generated release notes.

## Local development

Run `make dev-demo-up` for the [two-user Docker demo](docs/dev-demo.md) with a shared room ready to use.
For a manual session with no rooms, use `make test-web-up`. Run `make test-web` for a disposable two-user browser
test. See [Web tests](docs/docker-build.md#web-tests).

For a containerized toolchain, run `make docker-build` to compile and package, or `make docker-test` to run backend
tests.

The server requires Linux and Python 3.12+. For the full backend suite, use Docker: some tests require Linux peer
credentials and separate UIDs. The bridge test uses Node, and the panel test uses Chrome or Chromium and a built
bundle. Local packaging requires Bun and the locked dependencies in `extension/`. Production requires
separate Linux accounts, OpenChamber Web 2.11.0 or later with extensions enabled, and a compatible OpenCode server.

```bash
npm ci --prefix extension --ignore-scripts
extension/node_modules/.bin/tsc --project extension/tsconfig.json
python3 scripts/build.py
python3 -m unittest discover -s tests -v
```

`make docker-build` and `python3 scripts/build.py` both update `extension/panel/main.js` and print the package
location. Set `ROOMS_OUTPUT_DIR` to choose a destination instead of a fresh temporary directory.

### Static analysis

Run `make docker-lint` with Docker Compose or install the development tools locally with Python 3.12+ and Node 22.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-lint.txt
npm ci --prefix extension --ignore-scripts
make lint
```

- `make lint-code` runs Ruff and mypy on Python, including tests and `roomsctl`. TypeScript checks the panel,
  including indexed access. Node checks the bundled panel and service syntax. Biome checks TypeScript, JavaScript,
  HTML and JSON. ShellCheck checks Bash scripts, `sh -n` checks OpenRC syntax and yamllint checks YAML files.
- `make lint-docs` checks Markdown structure, local links and heading anchors with rumdl, Bash examples with
  ShellCheck and spelling with codespell. It also loads `config.example.json` in a temporary directory to compare
  paths and account settings with the extension manifest and systemd unit. It needs only the Python tool environment.

Both checks run without rewriting files. Edit the panel sources in `extension/panel/*.ts` and rebuild to update
the generated `main.js`. GitHub Actions runs the checks on pushes and pull requests.

## Web installation

User and group names are configurable. Examples use `room1` for the owner account, `user1` and `user2` for
collaborators, and `room-members` for the socket access group. These are illustrative Linux account names, not required
names; `room1` is not a room ID.

1. Configure the server using [`docs/administration.md`](docs/administration.md).

2. Start the server with OpenRC or systemd as described in the guide. For a foreground run from the extracted
   server directory, use the configured owner and socket access group. Proceed only if `check` reports success.

   ```bash
   sudo -u room1 -g room-members ./roomsctl check --config /etc/openchamber-rooms/rooms.json
   sudo -u room1 -g room-members ./roomsctl serve --config /etc/openchamber-rooms/rooms.json
   ```

3. In each web instance, open **Settings → Extensions**, upload `rooms-web.zip`, and select **Allow and enable**.

4. In Rooms, the owner shares a session and invites collaborators (for example, `user1` and `user2`).

Invite only trusted people: they share the owner's session history and agent permissions. Spec locking applies only to
cooperating Rooms API clients, not external editors or agent writes.

## Validation limitations

- Configure either a direct OpenCode connection or the owner's protected local OpenChamber proxy on the server.
  The panel never receives OpenCode credentials.
- The browser suite uses real OpenChamber and OpenCode servers with a deterministic local model provider.
  Fast tests use an injected adapter and simulated host. There is no fallback mode for deployment.
