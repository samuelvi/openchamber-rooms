# Validation status

Rooms is a prototype. Packaging checks and simulated backend tests do not establish compatibility with real OpenChamber
or OpenCode instances.

## Contract baseline

The adapter targets OpenCode **2.6.4**, not an unversioned development API. Source references:

- [Session routes](https://github.com/anomalyco/opencode/blob/v2.6.4/packages/protocol/src/groups/session.ts): response
  envelopes, asynchronous prompt admission, idempotent message IDs, inbox lookup, and forms.
- [Message routes](https://github.com/anomalyco/opencode/blob/v2.6.4/packages/protocol/src/groups/message.ts): paginated
  `{data, cursor}` history.
- [Session messages](https://github.com/anomalyco/opencode/blob/v2.6.4/packages/schema/src/session-message.ts)
  use `type` to identify user text and assistant text blocks. Rooms returns the sender as `role` in `chat.history`.
- [Permission routes](https://github.com/anomalyco/opencode/blob/v2.6.4/packages/protocol/src/groups/permission.ts):
  session-scoped listing and decisions.
- [Form schema](https://github.com/anomalyco/opencode/blob/v2.6.4/packages/schema/src/form.ts): field and answer shapes.
- `@openchamber/sdk@2.11.1`, `API.md` and `GUEST_SERVICES.md`: `open` actions arrive via `onItem`, including the initial
  ready item. The bridge uses a service port, bearer token and named socket. The panel switches to byte transport
  for requests over 64,000 characters.

The panel polls every five seconds while visible, unless a dialog is open or a refresh is in progress. Rooms
extracts user and assistant text from the latest 100 delivered events, oldest first. It omits tool output, reasoning,
files and synthetic events. Each text is limited to 128 KiB plus a truncation notice, with a 1 MiB JSON budget for
recent messages. The server rejects upstream responses above 16 MiB. Only the owner can allow once or reject. Forms
support standard string, numeric, boolean, and selection fields; external/custom-option forms direct users to the
original interface.

Uncertain submissions are not resent automatically. “Check uncertain delivery” searches the upstream message and inbox
IDs. If neither confirms acceptance, the submission remains uncertain. A process restart marks in-flight submissions
uncertain. Cancellation applies only before dispatch. The panel can recover uncertain sends from the current user's 25
most recent submissions in the selected room chat. OpenCode acceptance means the message was queued, not that
the agent finished.

Spec responses identify files by `name`. Both `specs.acquire` and `specs.renew` return `token`, `generation` and
`expiresAt`. Renewing an active reservation changes only its expiry time.

Spec reservations protect cooperating clients within one Rooms server process. External filesystem writers do not
participate. A process lock enforces one server per database; use a distinct socket for each database.

## Local checks

- `make test-web` runs the five-account Web fixture described in `docs/docker-build.md` in the source checkout.
  It builds the extension, signs in to all Web instances, grants service access and drives the extension in Chromium.
- `make lint` and `make docker-lint` run static analysis on the source code, configuration and Markdown guides.
- `make docker-test` includes isolated root-only tests for peer identity and a room shared by an owner and two distinct
  collaborator UIDs. They cover invitations, author attribution and revocation without changing host accounts. OpenCode
  is simulated.
- `make docker-build` type-checks TypeScript, bundles the panel and checks the SDK manifest and archives.
- After building, `python3 -m unittest tests.test_panel -v` uses local Chrome or Chromium with a temporary profile. The
  fixture drives the real SDK via `postMessage` and simulates the OpenChamber host and service. It exercises two
  initial Share actions, a conditional form field, a late history response, a disconnected editor and a large save.
  It also checks that sharing a secondary chat selects the right project, and that losing access clears
  privileged actions and chat contents before reconnecting as a member.
  The test skips when the browser is absent.

## Live integration checks

All 17 browser scenarios passed on OpenChamber Web 2.11.0 and 2.11.1 with OpenCode 2.6.4 and extension SDK
2.11.1 in Linux containers. The fixture installed the same ZIP in five Web instances and replaced it on the owner.
The owner created a room from the sidebar, reused it from **Export → Share in Rooms**, renamed it and verified
the result after restarting Rooms. A second Linux user joined by invitation, sent a message to the selected chat
and edited a Markdown file. The owner saw the message once in the native conversation and read the updated file.
The suite checked another chat and project, closing and reopening, deleting and creating a fresh room, and a
stale delete confirmation. In the isolation scenario each member sees a different room. A deterministic local
provider requests a shell command through OpenCode in each worker. The test checks the result in the chat and the
file written in each project. The browser also opens each member's project in the native Files panel, checks
cross-project denials, adds B to room A with a separate chat and removes that grant while B stays available to
the second member. The primary and supplementary group members receive direct invitations. An individually
eligible account requests access through the panel, receives approval, reads an existing conversation and loses
file access on suspension. Reactivation leaves its projects empty. The applicant also cancels a request, reads
a rejection notification, rejoins by direct invitation and leaves the room. A fifth account reaches the socket
but is denied by Rooms. These checks cover the Docker Web integration with synthetic data.

In earlier owner-only proxy checks on OpenChamber Web 2.11.1 the extension connected through the host service.
Browser checks confirmed that the owner could select projects and that two distinct member accounts had no owner
controls. With a temporary Rooms database, the owner could resolve existing sessions and read history, permission
requests and forms through the protected local OpenChamber proxy. These checks did not submit prompts or invite
other accounts to existing sessions.

## Conversation transfer

The automated browser environment runs a synthetic transfer between an independent OpenCode store and worker A
(`docker/test/web/continuity.py` in the source checkout). It uses the experimental export and import operations in the
[2.6.4 protocol](https://github.com/anomalyco/opencode/blob/v2.6.4/packages/protocol/src/groups/session.ts).
In the tested run the session ID, visible message IDs and text survived import at a new project directory.
The worker answered a follow-up. The original conversation remained unchanged. This establishes that an
independent copy can continue a short synthetic chat. It does not establish synchronization, safe handling of
private transcripts, portability of tools or credentials, or compatibility with every OpenCode version.
An export can include hidden data. Rooms has no automatic path for importing personal histories or authorizing
access to the personal agent. The demo and manual Web environments skip this test.

## Required before real-data use

- Verify worker isolation, prompt delivery, owner permission decisions and form replies on the target installation.
- Exercise a shared conversation with the owner and two distinct Linux collaborators through actual web instances.
- Test membership revocation, room closure, concurrent submissions and saves, disconnects, and restart recovery.
- Verify systemd or OpenRC startup after reboot, backups, rollback and write access to configured spec roots.

The test fake is injected by tests only. There is no operational fallback backend.
