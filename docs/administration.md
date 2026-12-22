# Administration

This guide applies to the prototype. See [validation status](validation.md) before sharing sessions.

## Account and group names

Names are deployment choices, not application requirements. This guide and the example configuration use:

- `room1`: the Linux owner account that runs Rooms and owns the shared OpenCode sessions. This is an account name, not a
  room ID.
- `user1` and `user2`: collaborator accounts, each running their own OpenChamber Web instance.
- `room-members`: the dedicated Linux group allowed to access the Rooms socket.

Replace these examples with your own existing accounts and chosen group. Keep `owner`, `members`, and project paths in
`config.example.json` consistent with your deployment. Configure the socket access group in the service manager.

## Preparation

The service files expect Python 3.12+ and the server in `/opt/openchamber-rooms`.
For a fresh installation, extract the verified archive and run the remaining commands from that directory.

```bash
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
socket requires updating the extension manifest and rebuilding it, as well as adjusting the service paths.

Project IDs must contain a non-whitespace character, have at most 256 characters and contain no NULs.
Each project in the example defines `directory` (the chat's exact working directory) and `specs` (a directory
inside it). Both paths are relative to the configuration file unless absolute. The owner can select up to 250 recent
top-level, unarchived sessions in that directory. The server checks the destination again when sharing.
With `members` configured, every project needs all four fields in the example. An optional `label` provides a
display name in the project selector and Web sidebar. Legacy shared `opencode_url` or
`openchamber_port` configurations and string project paths remain available only for owner-only use.

## Checking and starting

Check the configuration with the same owner and effective group that the service will use.

```bash
sudo -u room1 -g room-members ./roomsctl check --config /etc/openchamber-rooms/rooms.json
```

Expect `OK: configuration is valid`. This checks local paths, private sockets and credentials. It does not
contact OpenCode or check stored room bindings. A missing worker at startup blocks startup. If a running worker
disconnects, its requests fail without switching to another agent.
Restart the participating Web processes after changing group membership so they inherit the new groups.

Choose one service manager below. Both create the runtime and database directories on startup. If you change
their locations, update the service file as well. For a foreground run, replace `check` with `serve` in the last
command and keep the same owner and group.

### OpenRC

Install the [OpenRC script](../deploy/openchamber-rooms.initd) on a system with `supervise-daemon`.
To change the default account and group, set `command_user="room1:room-members"` with your own names
in `/etc/conf.d/openchamber-rooms` before starting.

```bash
sudo install -m 0755 deploy/openchamber-rooms.initd /etc/init.d/openchamber-rooms
sudo rc-service openchamber-rooms start
sudo rc-service openchamber-rooms status
sudo rc-update add openchamber-rooms default
```

Use `sudo rc-service openchamber-rooms stop` to stop the server.

### systemd

Set `User=` and `Group=` in the [systemd unit](../deploy/openchamber-rooms.service) to the owner and socket
access group. Replace the example spec directory in `ReadWritePaths=` with every configured spec root.
With `ProtectSystem=strict`, saves require these paths to exist and be writable by the owner.

```bash
sudo install -m 0644 deploy/openchamber-rooms.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now openchamber-rooms.service
sudo systemctl status openchamber-rooms.service
```

Use `sudo systemctl stop openchamber-rooms.service` to stop the server.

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
It preserves audit entries, the original OpenCode chat and project files. Previously submitted actions may finish.
Wait for an in-flight dispatch to finish before retrying. Sharing the same session later creates a fresh room
without previous invitations. If another window changed the room, cancel, refresh and check the new details.

The server requires Linux, configured users, existing project roots and a protected upstream. It uses `SO_PEERCRED`;
it does not trust a username sent by the browser.

## Upgrade and rollback

Upgrade the server and extension together. A 0.4.0 panel expects a project list on every room. Earlier servers
cannot supply that list. Check the new server against the intended configuration before replacing the extension.
For paths such as `repo/.openchamber-rooms/specs`, set `directory` explicitly to `repo` and `specs` to the
existing spec path. Check which files and tools each worker will see before enabling collaboration.

Stop Rooms and back up the configuration and database, including any SQLite WAL files. When moving from a shared
server to isolated workers, use a **new database path**. Create clean project sessions, share them and invite
members again. Keep the old database and sessions private. Rooms refuses old invitations with missing bindings
or a changed project directory, specs path or socket path. Never repurpose the same paths for different data.
Existing isolated databases upgrade to schema 2. Each former single-project room retains its chat and members.
Submissions are associated with their original session. Run `check`, then `serve` and verify room membership.

To roll back, stop the server and restore the matching database backup, configuration, server and extension together.
Keep collaborators disconnected if the old version uses a shared agent. Verify the original sessions and files.
