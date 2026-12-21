# Docker build and test environment

Requires Docker Engine with Compose v2 and Make on the host. Python, Node, Bun, and the extension SDK run inside the
image.

```bash
make docker-build
make docker-test
make docker-lint
```

`docker-build` runs the backend tests, compiles the extension, checks JavaScript syntax and SDK packaging, verifies
archive contents and checksums, and exports:

- `extension/panel/main.js`
- `dist/rooms-web.zip`
- `dist/rooms-server.tar.gz`
- `dist/SHA256SUMS`

The image includes Python 3.12, Node 22 and Bun 1.3.14. During image creation, `npm ci` installs TypeScript and
`@openchamber/sdk` from the [lockfile](../extension/package-lock.json). The Docker build context keeps local
`extension/node_modules` out of the image. The build runs strict TypeScript checks before bundling. Python and Node
image tags track their release lines; the image is not a byte-for-byte reproducible toolchain.

`docker-lint` builds a separate stage with the tools in `requirements-lint.txt` and runs
[`make lint`](../README.md#static-analysis) without mounting the checkout. When adding new source directories, update
the build context allowlist in `.dockerignore` so the container checks them too.

Image creation requires registry and package-network access. Build and test containers run without network access, using
the host user's UID/GID. Output files retain that ownership. Compilation uses a private temporary copy; only verified
artifacts are copied into the checkout. The build replaces the four output files above.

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
