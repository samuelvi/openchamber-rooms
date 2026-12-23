# OpenChamber Rooms · Web

Share project files and OpenCode sessions across individual OpenChamber Web instances. A configurable owner
manages private rooms. Eligible Linux users join by invitation or request access with the owner's approval.

**Status:** prototype. This checkout requires a separate OpenCode worker for each shared project.
The [Docker demo](docs/dev-demo.md) uses two isolated workers and five Web accounts.
Install the 0.5.0 server and extension together when building from this checkout.

## Documentation

- [Room access](docs/access.md) — request approval, invite members, review access and withdraw grants.
- [Project isolation demo](docs/dev-demo.md) — test two rooms with different members in Docker.
- [Docker build and test environment](docs/docker-build.md) — build packages, run tests and publish a release.
- [Administration](docs/administration.md) — configure accounts, install the service and upgrade or roll back.
- [Validation status](docs/validation.md) — check tested versions, coverage and remaining integration checks.
- [Security policy](SECURITY.md) — understand the trust model and report issues privately.
- [Example configuration](config.example.json) and [Rooms API contract](contracts/v1.json).

## Sharing through rooms

The owner assigns one or more projects to each room and invites members. Each project in a room has its own
OpenCode chat. Participants switch projects in Rooms to change the chat, agent and editable specs together.

The owner controls membership and decides agent permission requests. Rooms sends requests to the selected
project's private OpenCode socket. The deployment must isolate each worker's files,
credentials, tools and network. Rooms sharing one project share its files and agent privileges.

Open **Rooms → + Create room**, select the project and chat, check the suggested name and choose **Create room**.
Alternatively, open a chat's **Export → Share in Rooms** action to preselect that chat.
Use **Add project** to attach another project and an unused chat. **Remove project** withdraws that grant.
Use **Members** to invite or remove an eligible account, or generate a request link. Review pending requests
under **Access requests**. The **•••** menu lets the owner edit the room name, close
or reopen a room, or permanently delete it. Deletion leaves the original conversation and project files intact.
Members open Rooms in their own instances to see the shared chat. The service uses the Linux account behind each
connection; separate browser logins running under one Linux account do not count as separate identities.

With the [Web integration](docs/administration.md#native-projects-for-members), **Projects** shows each member
the union of projects assigned through active rooms. **Files** provides read-only browsing. Reload Web after a
membership change. Rooms rechecks each file request even if a stale project remains visible in a browser.

Open and edit the selected project's Markdown specs in the panel. Editing uses
cooperative reservations and version checks. External editors and agent writes do not participate in this locking.

## Releases

For this checkout, [build the matching packages](docs/docker-build.md) with `make docker-build`.
For a published version, download all three files from the same
[GitHub release](https://github.com/samuelvi/openchamber-rooms/releases).
The web extension is `rooms-web.zip`. The server archive `rooms-server.tar.gz` includes `roomsctl` and
[OpenRC and systemd service files](docs/administration.md#checking-and-starting).
Verify both archives in the download directory before installing them.

```bash
sha256sum --check SHA256SUMS
```

Pushing a new `vMAJOR.MINOR.PATCH` tag triggers the [release workflow](.github/workflows/release.yml).
GitHub Actions tests the tagged code, builds the packages and publishes them with generated release notes.

## Local development

Run `make dev-demo-up` for the [Docker demo](docs/dev-demo.md) with rooms A and B ready to use.
The owner sees both [sample projects](docs/dev-demo.md#where-to-find-the-projects) in the sidebar.
Two users start with one project each, one can request access, and one is ineligible.
For a manual session with no rooms, use `make test-web-up`. Run `make test-web` for a disposable five-account browser
test. See [Web tests](docs/docker-build.md#web-tests).

For a containerized toolchain, run `make docker-build` to compile and package, or `make docker-test` to run backend
tests.

The server requires Linux and Python 3.12+ linked to SQLite 3.35.0+. Some tests require Linux peer
credentials and separate UIDs. The bridge test uses Node, and the panel test uses Chrome or Chromium and a built
bundle. Local packaging requires Bun and the locked dependencies in `extension/`. For collaboration, use
separate Linux accounts, OpenChamber Web 2.11.0 or 2.11.1 with extensions enabled, and isolated OpenCode workers.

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

- `make lint-code` runs Ruff and mypy on Python, including tests, installers and `roomsctl`. TypeScript checks
  the panel, including indexed access. Node checks the bundled panel, service, deployment modules and Web tests.
  Biome checks TypeScript, JavaScript, HTML and JSON. ShellCheck checks Bash scripts, `sh -n` checks OpenRC
  syntax and yamllint checks YAML files.
- `make lint-docs` checks Markdown structure, local links and heading anchors with rumdl, Bash examples with
  ShellCheck and spelling with codespell. It also loads `config.example.json` in a temporary directory to compare
  paths and account settings with the extension manifest and both service templates. It verifies package versions
  and direct README links to every guide. `make docker-build` checks local links again inside the extracted package.

Both checks run without rewriting files. Edit the panel sources in `extension/panel/*.ts` and rebuild to update
the generated `main.js`. On pushes and pull requests, GitHub Actions runs the checks and Docker tests, builds the
packages and rejects a committed panel bundle that differs from the Docker build.

## Web installation

User and group names are configurable. Examples use `room1` for the owner account, `user1` and `user2` for
collaborators, and `room-members` for the socket access group. These are illustrative Linux account names, not required
names; `room1` is not a room ID.

1. Configure the server using [`docs/administration.md`](docs/administration.md).
   Native project visibility requires the Web integration on each member instance in addition to the extension.
   Its installer accepts only Web 2.11.0 and 2.11.1 with the expected route layout.

2. Start the server with OpenRC or systemd as described in the guide. For a foreground run from the extracted
   server directory, use the configured owner and socket access group. Proceed only if `check` reports success.

   ```bash
   sudo -u room1 -g room-members ./roomsctl check --config /etc/openchamber-rooms/rooms.json
   sudo -u room1 -g room-members ./roomsctl serve --config /etc/openchamber-rooms/rooms.json
   ```

3. In each Web instance, open **Settings → Extensions**, upload `rooms-web.zip`, and select **Allow and enable**.
   Administrators can also [install the ZIP per account](docs/administration.md#extension-installation).

4. In Rooms, the owner shares an isolated session and invites collaborators or approves their requests.

Invite only people cleared for the project's data, existing session history and enabled agent tools.
Spec locking covers cooperating Rooms API clients. External editors and agent writes bypass it.

## Validation limitations

- [Configure isolated workers](docs/administration.md#project-workers) before inviting members.
  The panel never receives OpenCode credentials. Rooms cannot verify the worker's mounts or network policy.
- The browser suite uses real OpenChamber and OpenCode servers with a deterministic local model provider.
  Fast tests use an injected adapter and simulated host. There is no fallback mode for deployment.
