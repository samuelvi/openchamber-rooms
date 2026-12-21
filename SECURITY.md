# Security policy

## Scope

OpenChamber Rooms is a prototype. This repository does not specify a security support period for any release.
Check the [validation status](docs/validation.md) before using real data. Install the server and extension from
the same release and follow the [administration guide](docs/administration.md).

Members share the owner's agent permissions and session history. Use separate Linux accounts and invite only
trusted collaborators. Revocation prevents further access through Rooms; it cannot recall messages or stop work
already submitted to OpenCode.

## Private reports

Use **Security → Report a vulnerability** on GitHub if available. Otherwise, contact the repository owner privately
to agree on a secure channel before sending details. Keep sensitive reports out of public issues and pull requests.

Include the affected release or commit, operating system, OpenChamber and OpenCode versions, connection mode,
expected behavior and observed impact. Use synthetic data. Omit credentials, browser cookies, private session
content, project files and database dumps.
