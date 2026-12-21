# Docker build and test environment

Requires Docker Engine with Compose v2 and Make on the host. Python, Node, Bun, and the extension SDK run inside the
image.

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

Image creation requires registry and package-network access. Build and test containers run without network access, using
the host user's UID/GID. Output files retain that ownership. The builder works on a private copy and exports files
after verification. Reusing an output directory replaces the two archives and their checksum file.

## Publishing a release

Push a new tag in the form `vMAJOR.MINOR.PATCH` on the commit to release. The
[Release workflow](../.github/workflows/release.yml) runs the linters and tests, then sets `ROOMS_RELEASE_VERSION`
from the tag so the packaged extension has the matching version. This changes only the builder's private copy.
The workflow tests the compiled panel and transfers the packages to a separate publishing job. That job verifies
`SHA256SUMS` and attaches `rooms-web.zip`, `rooms-server.tar.gz` and `SHA256SUMS` to the GitHub release.

## Template adaptation

This setup follows `docker_base_01`'s separate `docker/dev` and `docker/test` Compose files, shared scripts, and
checkout isolation. Compose project names contain a project slug, environment, and hash of the canonical checkout path.
Set `PROJECT_NAME` to change the slug.

These are one-shot build and test jobs, so they need no published ports, fixed container names, persistent volumes, or
port slots. Containers are removed after execution. Images remain available for reuse. The build context excludes
backups, credentials, previous archives, and unrelated files through an allowlist in `.dockerignore`.

This environment validates packaging and simulated backend behavior. It does not start OpenChamber or OpenCode, or
complete real multi-user validation. Run the [browser fixture](validation.md#local-checks) separately on the host after
building.
