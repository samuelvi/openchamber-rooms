# Administration

This guide covers a single Rooms 0.5.0 service shared by multiple Web instances on Linux. Start with synthetic
sessions and see [validation status](validation.md) before sharing real data. For an existing installation,
read [Upgrade and rollback](#upgrade-and-rollback) before changing any files.

## Account and group names

Names are deployment choices, not application requirements. This guide and the example configuration use:

- `room1`: the Linux owner account that runs Rooms and owns the shared OpenCode sessions. This is an account name, not a
  room ID.
- `user1` and `user2`: collaborator accounts, each running their own OpenChamber Web instance.
- `room-members`: the dedicated Linux group allowed to access the Rooms socket.

Replace these examples with the site's accounts and groups. One Rooms server, one database and one socket
serve all participants. Each Web process must run as its own Linux account. Install the same plugin in each.

- `owner` names the only administrator. The server runs as that user. The database records the username and UID.
- `member_groups` lists Linux groups. Primary and supplementary memberships count. Group discovery excludes UIDs
  below 1000 and UID 65534. Review the eligible directory for service accounts on the host.
- `members` adds individual usernames, including exceptions to the group filter. Both lists default to empty.
  Membership in any configured group **or** an individual entry makes an account eligible. Only a room grant
  gives access. Suspensions take precedence. An individual entry remains effective after group removal.
- `access_requests.enabled` defaults to `false` for existing installations. The example enables it.
  `expiration_days` is an integer from 1 to 365, default 7. A link and each submitted request have separate
  lifetimes starting at creation. Disabling requests and restarting invalidates outstanding codes and requests.

The socket access group is independent of the eligibility policy. The example uses `room-members` for both.
For multiple eligibility groups, give participating users access to the common socket via a dedicated group or
persistent ACLs. The service must recreate access on restart. Never grant group read access to a worker credential,
the database or an actual repository. Run `roomsctl check` and restart Rooms after editing the configuration.
Day-to-day [access management](access.md) happens inside the plugin.

Rooms checks eligibility on each operation, on startup and when the owner lists users or requests. A shared
server also checks active memberships and pending requests every 30 seconds, even with no Web clients.
Observed loss of eligibility or a changed member UID withdraws grants and leases. Unix directory lookups
expose current membership, not a history of changes.
**Suspend the user in Rooms before removing a group or reusing an account**, including during downtime.
If removal and rejoining happen between checks, Rooms cannot infer the interruption. On reinstatement, reactivate
the account and grant access explicitly. Directory enumeration depends on the system's name service.

## Preparation

The host needs Python 3.12+ linked to [SQLite 3.35.0+](https://www.sqlite.org/lang_returning.html) and either
systemd or OpenRC. Each account needs its own authenticated Web instance.
The example uses `/opt/openchamber-rooms` for the extracted package.
For a fresh installation, verify the checksums in the download directory and extract into an empty directory.
Run the remaining examples from the extracted package unless stated otherwise.

```bash
sha256sum --check SHA256SUMS
sudo install -d -m 0755 /opt/openchamber-rooms
sudo tar --no-same-owner -xzf rooms-server.tar.gz -C /opt/openchamber-rooms
cd /opt/openchamber-rooms || exit 1
```

On Linux, create a dedicated group and grant socket access only to participating accounts. The following example assumes
the three user accounts already exist:

```bash
sudo groupadd --system room-members
sudo usermod --append --groups room-members room1
sudo usermod --append --groups room-members user1
sudo usermod --append --groups room-members user2
sudo install --directory --owner room1 --group room-members --mode 0750 \
  /run/openchamber-rooms /etc/openchamber-rooms
sudo install --directory --owner room1 --group room-members --mode 0700 \
  /var/lib/openchamber-rooms
```

For a fresh install, copy [`config.example.json`](../config.example.json) and edit the installed file. The following
commands replace existing files. Skip them on upgrades.

```bash
sudo install --owner room1 --group room-members --mode 0600 config.example.json /etc/openchamber-rooms/rooms.json
```

## Project workers

For collaboration, provision one isolated OpenCode worker per project before starting Rooms. The server routes
requests by the selected project and checks the session directory before forwarding chat, permission and form
operations. It cannot verify the worker's mount table or network. Two servers running as the same unrestricted
host user can still access each other's files.

1. Give each worker a separate container or VM, home, OpenCode state, credentials and model configuration.
   Mount only its project at the same absolute path as `directory` on the controller. Use disjoint project roots.
   Keep the Rooms socket, database, configuration, other repositories, Docker socket and host home outside the worker.
   Prevent member accounts and personal agents from directly reading projects or calling workers.
2. Disable external networking and use a local provider, as in the Docker demo. If external inference is necessary,
   authorize only the required provider through a controlled gateway. Restrict plugins, tools and tokens to the project.
   The demo's fixed provider and public Web password are for synthetic data only.
3. Run OpenCode on the worker's loopback interface with a unique random password. On the controller, store the
   matching value in `opencode_password_file` outside the project. For a new `main` project, prepare the file with:

```bash
sudo install --owner room1 --group room-members --mode 0600 /dev/null \
  /etc/openchamber-rooms/main.password
```

Populate the file securely. Never commit credentials. Give each worker a dedicated socket directory, mounted
read-only on the controller. Protect its parent against replacement by other users. The socket must be private
to the Rooms owner; map the numeric UID accordingly. For the example, copy the packaged
[bridge](../deploy/project-bridge.mjs) into the worker and supervise this command **inside that worker**
with Node 24, using its actual loopback port:

```bash
node /opt/openchamber-rooms/deploy/project-bridge.mjs worker /run/rooms-main/api.sock 4096
```

Set `opencode_socket` to the controller's path to this socket. Rooms connects directly over Unix sockets.
The demo also uses a local TCP bridge for the owner's native Web chat on A. It is unnecessary for Rooms.
Create a top-level session on each worker in its configured directory. Before inviting anyone, verify that each
worker can read, write and execute in its project and cannot reach any other project or its API. Confirm that
the member accounts cannot reach those files or APIs directly. Repeat after changing mounts, tools or network policy.

## Paths and projects

Relative paths start at the directory containing the configuration file, regardless of the launch directory. Existing
absolute paths still work. The example resolves to `/run/openchamber-rooms/rooms.sock`,
`/var/lib/openchamber-rooms/rooms.sqlite3`, the adjacent password file and `/srv/openchamber-rooms/main/specs`. Choose
an existing spec directory inside the session directory. For a relocatable checkout, use `../main` for `directory`
and `../main/specs` for `specs`. The packaged extension expects `/run/openchamber-rooms/rooms.sock`. Changing the
socket requires selecting the new socket for the extension in Web and adjusting the service paths.
The native adapter expects virtual directories under `/run/openchamber-rooms/shared`, next to the standard socket.

Project IDs must contain a non-whitespace character, have at most 256 characters and contain no NULs.
Each project in the example defines `directory` (the chat's exact working directory) and `specs` (a directory
inside it). Both paths are relative to the configuration file unless absolute. The owner can select up to 250 recent
top-level, unarchived sessions in that directory. The server checks the destination again when sharing.
With members, eligibility groups or access requests enabled, every project needs all four fields in the example.
An optional `label` provides a display name in the project selector and Web sidebar. Legacy `opencode_url` or
`openchamber_port` configurations and string project paths remain available only for owner-only use.

## Versioned installation

The [staging tool](../deploy/stage_server.py) copies the server to a new directory outside the package
and generates systemd and OpenRC files using the configured owner, spec directories and chosen socket group.
Use a trusted parent directory. Run this after editing the configuration and preparing the workers:

```bash
sudo python3 deploy/stage_server.py --config /etc/openchamber-rooms/rooms.json \
  --socket-group room-members --destination /opt/openchamber-rooms-0.5.0
```

The tool leaves the running service, accounts, database and workers unchanged. It expects the default runtime
and state directories, simple Unix names and absolute paths without spaces or shell syntax. If those constraints
do not fit, adapt the packaged service templates manually. Review the rendered owner, group, executable path
and writable directories. Keep the extracted package for the Web installers and the previous version for rollback.

## Checking and starting

Check the configuration with the same owner and effective group that the service will use.

```bash
sudo -u room1 -g room-members /opt/openchamber-rooms-0.5.0/roomsctl check --config /etc/openchamber-rooms/rooms.json
```

Expect `OK: configuration is valid`. This checks local paths, private sockets and credentials. It does not
contact OpenCode or check stored room bindings. A missing worker at startup blocks startup. If a running worker
disconnects, its requests fail without switching to another agent.
Restart the participating Web processes after changing group membership so they inherit the new groups.

Choose one service manager below. Both create the runtime and database directories on startup. If you change
their locations, update the service file as well. For a foreground run, replace `check` with `serve` in the last
command and keep the same owner and group.

### OpenRC

Install the generated [OpenRC script](../deploy/openchamber-rooms.initd) on a system with `supervise-daemon`.
Verify `command_user` against the intended owner and socket group. Arrange for workers to start before Rooms.

```bash
sudo install -m 0755 /opt/openchamber-rooms-0.5.0/openchamber-rooms.initd /etc/init.d/openchamber-rooms
sudo rc-service openchamber-rooms start
sudo rc-service openchamber-rooms status
sudo rc-update add openchamber-rooms default
```

Use `sudo rc-service openchamber-rooms stop` to stop the server.

### systemd

Verify `User=`, `Group=` and `ReadWritePaths=` in the generated [systemd unit](../deploy/openchamber-rooms.service).
With `ProtectSystem=strict`, saves require the configured spec roots to exist and be writable by the owner.
Configure startup ordering for the site's worker services so the sockets exist before Rooms starts.

```bash
sudo install -m 0644 /opt/openchamber-rooms-0.5.0/openchamber-rooms.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now openchamber-rooms.service
sudo systemctl status openchamber-rooms.service
```

Use `sudo systemctl stop openchamber-rooms.service` to stop the server.

## Extension installation

Follow [Room access](access.md) for individual installation. To automate this step, run the packaged
[installer](../deploy/install_plugin.py) once per authenticated instance, under the intended account.
Use a trusted loopback port restricted to that UID, an existing private Web password file owned by the caller
and a ZIP previously verified against the trusted release checksum. Example for one instance:

```bash
python3 deploy/install_plugin.py --port 3102 --password-file "$HOME/.config/web.password" \
  --socket /run/openchamber-rooms/rooms.sock /path/to/rooms-web.zip
```

The script authenticates, uploads the ZIP, grants the `service` capability and checks activation. `--socket`
selects the extension binding explicitly. Without it, check the effective binding in Web, especially after
upgrading an account with an existing override. Add `--replace` only after backing up that account's previous
ZIP, service settings and binding. A failed upload or permission change can require restoring these through Web.
Repeat with each account's own port and credentials. Confirm the username and role inside Rooms and test an
invitation and revocation on synthetic data before onboarding the team.

### Connection checks

- If the panel reports an incompatible server, compare the installed extension version and effective socket
  with the service just started. A previous per-account override can still point to a personal server.
- For a connection error, check service status, socket ownership and `0660` permissions. Compare the Web process's
  effective groups with the socket group. A new login or Web restart may be needed after a group change.
- For an access denial, check **Users** for suspension, then check `members` and the account's primary and
  supplementary groups. An eligible account with an empty list needs an invitation or approval.
- If chat alone is unavailable, check the selected worker, its credential, session directory and archive state.
  Keep the original worker binding intact while diagnosing a failure.

## Native projects for members

The extension manages rooms. To also display shared projects in the native sidebar and Files panel, build a
dedicated member Web image with the packaged [integration script](../deploy/install-web.mjs). It modifies the
compiled routes of **@openchamber/web 2.11.0 or 2.11.1** in that image and rejects other package versions or mismatched
route layouts. Keep an unmodified image for rollback. The demo applies this step during its Docker build.
For a private build, run the following from the extracted server package against a **fresh copy** of Web:

```bash
node deploy/install-web.mjs /usr/local/lib/node_modules/@openchamber/web
```

Set `ROOMS_WEB_SOCKET=/run/openchamber-rooms/rooms.sock` in each member's Web process environment.
Leave it unset for the owner. Use separate Linux identities and private Web authentication. Both Web and its
personal OpenCode instance need to see the empty, read-only directories under `/run/openchamber-rooms/shared`.
The Rooms service creates those directories on startup. Only Rooms and the authorized project worker need the
real repository. The Web adapter runs in the member process and obtains permissions from the Rooms socket.

After a reload, **Projects** includes the union of active room assignments alongside personal projects. The
**Files** panel reads current UTF-8 files up to 256 KiB. Hidden entries, links, special files and other devices
are excluded. Both Files and Specs skip names starting with a dot or containing non-printable characters or
backslashes. These filters do not restrict the agent's own filesystem access. A browser can retain previously
displayed content. Access checks apply to every new request.
Use Rooms for shared changes and agent prompts. Personal sessions, terminal, Git and native saves operate
outside the shared repository. Removing this integration restores the standard sidebar without changing rooms.

## Room lifecycle

The owner opens **Rooms → + Create room**. If no sessions appear, first start a chat in the configured project,
then select **Refresh sessions**. The owner is the first member and cannot be removed. Sharing an active session
again selects its existing room. Editing the room name leaves the chat title and target unchanged.

**Add project** grants all members access to the chosen project and an unshared session. Select **Project**
to switch between chats and specs. **Remove project** removes only that assignment, releases its leases and
discards its local submission records. Keep at least one project or close the room. A second room can grant
the same project through a different session. Members retain file access until they lose the last active grant.

Closing a room preserves its session and history. Reopening retains the owner but removes collaborator access; invite
collaborators again explicitly.

**Delete room** permanently removes the room, memberships, local submissions and editing reservations.
It preserves audit and request history, the original OpenCode chat and project files. Submitted actions may finish.
Wait for an in-flight dispatch to finish before retrying. Sharing the same session later creates a fresh room
without previous invitations. If another window changed the room, cancel, refresh and check the new details.

The server requires Linux, configured users, existing project roots and a protected upstream. It uses `SO_PEERCRED`;
it does not trust a username sent by the browser.

## Upgrade and rollback

Upgrade the server and extension together. The 0.5 panel checks server capabilities and version at startup.
Check the new server against the intended configuration before replacing the extension.
For paths such as `repo/.openchamber-rooms/specs`, set `directory` explicitly to `repo` and `specs` to the
existing spec path. Check which files and tools each worker will see before enabling collaboration.

Stop Rooms and back up service definitions, configuration, client settings, plugin ZIPs and the database,
including any SQLite WAL files. Keep backups private and outside the checkout. When moving from a personal
server to isolated workers, use a **new database path**. Create clean project sessions, share them and invite
members again. Keep the old database and sessions private. Rooms refuses old invitations with missing bindings
or a changed project directory, specs path or socket path. Never repurpose the same paths for different data.
Existing isolated databases upgrade to schema 3. The first migration records the owner and UID atomically.
If that binding is subsequently missing, restore the verified backup. Check account identities before the
first upgrade: old grants contain usernames only. Eligible members keep their grants. Submissions stay with their
original sessions. A personal-proxy database can continue in owner-only mode. Run `check`, then `serve` and
verify room membership. Keep the same account, projects and worker paths during this step.

An OpenCode export/import can preserve the session ID and visible history while creating an independent copy.
See the [continuity test](validation.md#conversation-transfer). Review all transcript data and get explicit
approval before moving private content. A matching identifier does not synchronize two stores. Keep the original
private if live continuity is required. Never change stored bindings to bypass startup checks.

To roll back, stop the server and restore the matching database backup, configuration, server and extension together.
Keep collaborators disconnected if the old version uses a shared agent. Verify the original sessions and files.

## Ownership transfer

Stop Rooms, take the backups above, review every project and verify the successor's identity. Run the following
as the **current** owner with the existing configuration and workers available:

```bash
sudo -u room1 -g room-members /opt/openchamber-rooms-0.5.0/roomsctl transfer-owner \
  --to successor --config /etc/openchamber-rooms/rooms.json
```

This offline command changes the recorded owner, keeps rooms and audit history, withdraws all member grants,
leases and codes, and invalidates pending requests. The former owner loses room access. The administrator must
then update `owner`, the service account, runtime and state ownership, configuration access, worker UID mappings
and file permissions. Retain the verified worker bindings and remove any direct access by the previous owner.
Check, start, verify the new owner and reissue only reviewed grants. Editing `owner` alone fails startup.
For a failed transfer, restore the matching pre-transfer configuration, ownership, database and services together.
