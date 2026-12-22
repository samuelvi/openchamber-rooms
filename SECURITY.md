# Security policy

## Scope

OpenChamber Rooms is a prototype. This repository does not specify a security support period for any release.
Check the [validation status](docs/validation.md) before using real data. Install the server and extension from
the same release and follow the [administration guide](docs/administration.md).

An invitation grants access to the shared session history, project specs and actions available to the project agent.
Only the owner can approve permission requests in Rooms. Treat every enabled tool as available to every member
of that project. Use separate Linux accounts. Revocation prevents further access through Rooms; it cannot recall
messages or stop work already submitted to OpenCode.

The [project worker](docs/administration.md#project-workers) is the execution boundary. Run each worker in a separate
sandbox with private state, minimal credentials, a single project mount and restricted network access. Two sockets
pointing to processes with access to the same files do not isolate projects. Keep the controller, other workers,
personal Web instances and host services inaccessible from workers. Keep project files and endpoints inaccessible
to member accounts outside Rooms. Never put unrelated secrets in shared sessions, repositories or tool configuration.
The Docker demo uses public Web logins and synthetic data; anyone with local Web access can sign in as the owner.

## Private reports

Use **Security → Report a vulnerability** on GitHub if available. Otherwise, contact the repository owner privately
to agree on a secure channel before sending details. Keep sensitive reports out of public issues and pull requests.

Include the affected release or commit, operating system, OpenChamber and OpenCode versions, connection mode,
expected behavior and observed impact. Use synthetic data. Omit credentials, browser cookies, private session
content, project files and database dumps.
