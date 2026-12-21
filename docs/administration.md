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

Choose one connection mode. For a direct OpenCode connection, store the password in a file readable only by the owner:

```bash
sudo install --owner room1 --group room-members --mode 0600 /dev/null \
  /etc/openchamber-rooms/opencode.password
```

Populate the private file with the OpenCode password and set `opencode_url` to the owner's server.
Do not store credentials in the repository.

If OpenChamber manages OpenCode and rotates its credentials, use the owner's protected local OpenChamber API.
Replace both `opencode_url` and `opencode_password_file` with `"openchamber_port": 3000`, using the actual Web port.
This option connects only to `127.0.0.1` and requires OS access controls that restrict the port to the owner and
trusted services. Verify that other accounts cannot reach it. OpenChamber authenticates to OpenCode.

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
For older string entries ending in `/specs`, the parent is used as the chat directory for both selection and sharing.
If the chat runs in a different ancestor, set `directory` explicitly before upgrading. Other string entries keep
the **Share in Rooms** shortcut; set both fields to enable the selector.

## Checking and starting

Check the configuration with the same owner and effective group that the service will use.

```bash
sudo -u room1 -g room-members ./roomsctl check --config /etc/openchamber-rooms/rooms.json
```

Expect `OK: configuration is valid`. This checks local settings; it does not contact OpenCode.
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

## Room lifecycle

The owner opens **Rooms → + Create room**. If no sessions appear, first start a chat in the configured project,
then select **Refresh sessions**. The owner is the first member and cannot be removed. Sharing an active session
again selects its existing room. Editing the room name leaves the chat title and target unchanged.

Closing a room preserves its session and history. Reopening retains the owner but removes collaborator access; invite
collaborators again explicitly.

**Delete room** permanently removes the room, memberships, local submissions and editing reservations.
It preserves audit entries, the original OpenCode chat and project files. Previously submitted actions may finish.
Wait for an in-flight dispatch to finish before retrying. Sharing the same session later creates a fresh room
without previous invitations. If another window changed the room, cancel, refresh and check the new details.

The server requires Linux, configured users, existing project roots and a protected upstream. It uses `SO_PEERCRED`;
it does not trust a username sent by the browser.

## Upgrade and rollback

Stop Rooms and back up the database, including any SQLite WAL files, before replacing the server and extension.
Run `check` and start the server. First startup migrates existing rooms to schema version 1, adding a name, session
title snapshot and revision. Old rooms receive a name derived from their project and session ID. To roll back,
stop the server and restore the matching database backup, configuration, server and extension together.
Verify that the original sessions and files are still available.
