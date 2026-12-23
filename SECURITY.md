# Security policy

## Scope

OpenChamber Rooms is a prototype. This repository does not specify a security support period for any release.
Check the [validation status](docs/validation.md) before using real data. Install the server and extension from
the same release and follow the [administration guide](docs/administration.md).

An invitation grants access to every project in the room, including later additions, their shared session histories,
project text files, editable specs and actions available to the project agents. Grant access only to projects
whose entire contents can be shared. Keep secrets and unrelated files outside these roots.
Only the owner can approve permission requests in Rooms. Treat every enabled tool as available to every member
of that project. Use separate Linux accounts. Revocation prevents further access through Rooms; it cannot recall
messages or stop work already submitted to OpenCode.

One configured owner manages access. Group membership or an individual entry only permits participation.
Request codes contain 32 random bytes. The database stores a digest. Codes are intended for private delivery,
expire and can be rotated. The owner must approve each request. Request reasons and decisions remain in the
database, including after a room is deleted. Keep reasons free of credentials and sensitive data.
Follow the [offboarding procedure](docs/administration.md#account-and-group-names) before changing Unix
membership or reassigning an account. Rooms cannot detect a removal and rejoin that occur between lookups.
Host administrators and users with unrestricted control of the container runtime are inside the trust boundary.

Shared Web projects are virtual directories. Each listing, metadata lookup and text read is authorized through
the member's Unix identity. Closing a room or revoking a member blocks new access once no other room grants it.
Previously returned data, browser caches, screenshots and personal chat contents cannot be recalled.
The Web integration requires a dedicated, authenticated process for each member. Do not share a process or UID.
The native terminal and personal agents have no direct mount of the shared files.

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
