# Project isolation demo with Docker

Test one owner, two invited members, an applicant and an ineligible account. Each room uses an OpenCode worker with its
project mounted. The extension is installed and enabled. No host accounts, real projects or API keys are needed.

## Requirements

Run the commands from the repository root with Docker Engine running, Docker Compose v2 with `up --wait`,
Make, Bash and `sha256sum` on the host. The first build needs internet access and disk space for Chromium,
Node, Python, OpenChamber Web and OpenCode. Use synthetic data only.

## Startup

```bash
make dev-demo-up
```

Wait for both `Demo:` lines and five loopback URLs. Ports are assigned at startup.
The [fixture](../docker/test/web/start.py) runs five Web accounts in the controller. Two separate worker containers
have no external network. The [seed script](../docker/test/web/seed.py) connects to Rooms as `room1` to share
the sessions and invite `user1` and `user2`.

| Fixture | Initial value |
| --- | --- |
| Socket group | `room-members` |
| Eligibility group | `reviewers` (primary for `user1`, supplementary for `user2`) |
| Owner | `room1`, first Web URL |
| Member `user1`, second Web URL | `Sala A`, project `A`, chat `Review A` |
| Member `user2`, third Web URL | `Sala B`, project `B`, chat `Review B` |
| Individual entry `user3`, fourth Web URL | Can request access, no initial grant |
| Ineligible `user4`, fifth Web URL | Rooms denies access |
| Web password for all five accounts | `rooms-demo` |
| Project brief | `Specs → proyecto.md`, describing the catalog or orders |
| Editable spec | `Specs → note.md`, initially `Project A` or `Project B` |

## OpenChamber Web password

At **Unlock OpenChamber** (**Desbloquear OpenChamber**), enter **`rooms-demo`** for each URL. The URL selects
the account. The password stays the same after a reset, even when the ports change.

This password is public. Keep the demo on `127.0.0.1` and use synthetic data only. The separate `make test-web-up`
environment and the internal OpenCode servers still use generated passwords.

To check the URLs and passwords of the running demo:

```bash
make dev-demo-access
```

Each password appears below its URL. Rebuilding can replace a previous demo and discard its chats.

## Access request check

Use separate browser profiles for each account. As `room1`, open **Rooms → Sala A → Members → Generate link**.
Copy the value. As `user3`, open **Rooms → Request access**, paste it and send a request. No room or project
should be visible yet. As `room1`, open **Access requests**, check the applicant and project A, then approve.
Refresh `user3` and open Sala A. Verify access to its conversation and `note.md`. Suspend `user3` from **Users**
and check that new reads fail. Reactivation leaves the room list empty. `user4` cannot request access with the
same link. See [Room access](access.md) for all operations.

## Where to find the projects

The owner's **Projects** sidebar lists **Proyecto A · Catálogo** and **Proyecto B · Pedidos**.
The owner's native chat connects only to worker A. Use **Rooms** to open the shared chats on both workers.
If a room was deleted, its project remains registered. To share B again, select **Rooms → + Create room → B →
Review B**, name it `Sala B`, then invite `user2` under **Members**.

Members see their assigned projects under **Projects**, with a **· Rooms** suffix. Hover over the project,
select **+** and open **Files → specs → proyecto.md**. This view reads the shared files without mounting
the repository in the member's home. Use **Rooms → Sala A** or **Rooms → Sala B** to edit specs and use the
shared agent. The native session composer uses the personal agent.

### Multiple projects in one room

1. As `room1`, open **Rooms → Sala A → Add project**. Select **Proyecto B · Pedidos** and **Other B**.
   The separate **Review B** chat stays with Sala B.
2. Reload Web as `user1`. Both projects should appear under **Projects**. In Sala A, switch **Project** to B.
   Send `CHECK ISOLATION` and expect `B OK / A BLOCKED`. The chat and specs switch together.
3. As `room1`, select B in Sala A and choose **Remove project**. Confirm and reload Web as `user1`.
   Only A should remain. `user2` retains B through Sala B.

Rooms checks the updated grants on each new file request. Reloading updates the sidebar and clears the previous view.

## Sign-in and verification

Use separate browser profiles because cookies can be shared across ports on `127.0.0.1`.

1. As `room1`, open **Rooms**. Check **Members** in each room: `user1` belongs to A and `user2` to B.
2. As `user1`, verify that only **Sala A** appears. In its **Chat**, send `CHECK ISOLATION`.
   Expect `A OK / B BLOCKED`. In **Specs**, refresh and open `proof.md`. Expect `Executed A`.
3. As `user2`, verify that only **Sala B** appears. Send `CHECK ISOLATION` there.
   Expect `B OK / A BLOCKED` and `Executed B` in `proof.md`.
4. As `user1`, edit **Specs → note.md**, save and release. As `room1`, verify the change in A and
   the original `Project B` in B. Remove `user1` from A, then refresh `user1`'s room list. It should be empty.

The deterministic local provider requests a real OpenCode shell call for `CHECK ISOLATION`. The
[probe](../docker/test/web/probe.py) reads a marker, executes a script and writes the result in its own project.
It checks that the other marker cannot be opened for reading or writing and the other script cannot run.
It never overwrites the foreign marker. Other prompts receive `Rooms test reply`; free-form prompts do not test
the boundary.

## Shutdown and reset

The following command discards the demo containers, volumes, chats and files:

```bash
make dev-demo-down
```

To reset the demo, run `make dev-demo-up` after shutdown and use the URLs printed at startup.
Running `make dev-demo-up` on an unchanged, running demo reuses active rooms and restores missing invitations.
It preserves renamed rooms. If a room is closed, reopen it as the owner or reset the demo.

The demo has its own Compose project per checkout. For an empty room list, use
[`make test-web-up`](docker-build.md#web-tests). The automated `make test-web` suite uses a separate disposable
project and leaves both manual environments alone.
