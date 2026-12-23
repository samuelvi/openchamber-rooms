# Docker build and test environment

Run the commands from the repository root. The host needs Docker Engine with Compose v2, Make, Bash and
`sha256sum`. Python, Node, Bun and the extension SDK run inside the image.

```bash
make docker-build
make docker-test
make docker-lint
```

`docker-build` runs the backend tests, compiles the extension, checks JavaScript syntax and SDK packaging, and verifies
archive contents and checksums. It updates `extension/panel/main.js` for the local browser test. The two archives
and `SHA256SUMS` go into a new temporary directory printed at the start of the build.

To keep the files in a directory of your choice, set `ROOMS_OUTPUT_DIR` for either `make docker-build` or
`python3 scripts/build.py`. For example, run the following commands from the repository root.

```bash
export ROOMS_OUTPUT_DIR="$HOME/Downloads/rooms"
make docker-build
(cd "$ROOMS_OUTPUT_DIR" && sha256sum --check SHA256SUMS)
```

The image includes Python 3.12, Node 22 and Bun 1.3.14. During image creation, `npm ci` installs TypeScript and
`@openchamber/sdk` from the [lockfile](../extension/package-lock.json). The Docker build context keeps local
`extension/node_modules` out of the image. The build runs strict TypeScript checks before bundling. Python and Node
image tags track their release lines; the image is not a byte-for-byte reproducible toolchain.

`docker-lint` builds a separate stage with the tools in `requirements-lint.txt` and runs
[`make lint`](../README.md#static-analysis) without mounting the checkout. When adding new source directories, update
the build context allowlist in `.dockerignore` so the container checks them too.

Image creation requires registry and package-network access. The builder, lint and backend test jobs run without
network access, using the host user's UID/GID except for the root-only peer identity tests.
The builder works on a private copy and exports files
after verification. Reusing an output directory replaces the two archives and their checksum file.

## Publishing a release

Push a new tag in the form `vMAJOR.MINOR.PATCH` on the commit to release. The
[Release workflow](../.github/workflows/release.yml) runs the linters and tests, then sets `ROOMS_RELEASE_VERSION`
from the tag. A mismatched tag fails the build. Update the server, project, manifest and lockfile versions together.
The workflow tests the compiled panel and transfers the packages to a separate publishing job. That job verifies
`SHA256SUMS` and attaches `rooms-web.zip`, `rooms-server.tar.gz` and `SHA256SUMS` to the GitHub release.

## Template adaptation

This setup follows `docker_base_01`'s separate `docker/dev` and `docker/test` Compose files, shared scripts, and
checkout isolation. Compose project names contain a project slug, environment, and hash of the canonical checkout path.
Set `PROJECT_NAME` to change the slug.

These are one-shot build and test jobs, so they need no published ports, fixed container names, persistent volumes, or
port slots. Containers are removed after execution. Images remain available for reuse. The build context excludes
backups, credentials, previous archives, and unrelated files through an allowlist in `.dockerignore`.

## Web tests

`make test-web` builds the separate [web fixture](../docker/test/web/Dockerfile), starts it in a unique Compose
project, runs the browser suite and removes its containers, network and volumes on exit. Screenshots go to the
temporary directory printed by the command. Image creation needs network access and enough space for Chromium,
Node 24, Python 3.12 and both applications. The web fixture has its own network and no host project mounts.
The default Web version is 2.11.1. Run `ROOMS_WEB_VERSION=2.11.0 make test-web` to check the other supported
native integration. Both versions use OpenCode 2.6.4 and extension SDK 2.11.1.

For two preconfigured rooms with separate members, use the [development demo](dev-demo.md).
For manual testing starting with no rooms:

1. Run `make test-web-up`. The five Web addresses bind to random loopback ports. A new build can replace
   the disposable containers and their contents.
2. Run `make test-web-access` in a private terminal to display the generated Web passwords. Never paste the output
   into tickets or logs. Open the URLs in separate browser profiles so the sign-in cookies stay separate.
3. Use **Rooms → + Create room** on the first instance (`room1`). Choose project **A**, session **Review A**,
   and name the room `Sala A`.
   The test chat contains **Native marker** and an assistant reply. Invite `user1` from **Members**.
4. Open Rooms on the second instance (`user1`), select the room and send a message. The deterministic provider
   replies **Rooms test reply**. Check **Specs → note.md** in both windows.
5. Repeat with **B**, **Review B**, `Sala B` and `user2` on the third instance.
6. Exercise [access requests](dev-demo.md#access-request-check) with the fourth and fifth instances, then
   follow the [manual isolation check](dev-demo.md#sign-in-and-verification) in both chats.
7. Run `make test-web-down` to stop the manual environment and discard its data. Use synthetic data only.

Five Web processes run with distinct Linux UIDs and private homes in the controller. Rooms authenticates clients
over the shared Unix socket and uses private sockets to contact each project's offline worker. Each worker mounts
only its own project and API volume. The same extension is built from this checkout and enabled in all five instances.
