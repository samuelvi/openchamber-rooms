# Administration

This guide applies to the prototype. See [validation status](validation.md) before sharing sessions.

## Account and group names

Names are deployment choices, not application requirements. This guide and the example configuration use:

- `room1`: the Linux owner account that runs Rooms and owns the shared OpenCode sessions. This is an account name, not a
  room ID.
- `user1` and `user2`: collaborator accounts, each running their own OpenChamber Web instance.
- `room-members`: the dedicated Linux group allowed to access the Rooms socket.

Replace these examples with your own existing accounts and chosen group. Keep `owner`, `members`, and project paths in
`config.example.json` consistent with your deployment. Set `User=` and `Group=` in `deploy/openchamber-rooms.service` to
the chosen owner and socket access group. The group is an operating-system setting, not a JSON configuration field.

## Preparation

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

Copy [`config.example.json`](../config.example.json) to `/etc/openchamber-rooms/rooms.json` and choose one connection
mode. For a direct OpenCode connection, store the password in a file readable only by the owner:

```bash
sudo install --owner room1 --group room-members --mode 0600 /dev/null \
  /etc/openchamber-rooms/opencode.password
```

Populate the private file with the OpenCode password. Do not store credentials in the repository.

If OpenChamber manages OpenCode and rotates its credentials, use the owner's protected local OpenChamber API.
Replace both `opencode_url` and `opencode_password_file` with `"openchamber_port": 3000`, using the actual Web port.
This option connects only to `127.0.0.1` and requires OS access controls that restrict the port to the owner and
trusted services. Verify that other accounts cannot reach it. OpenChamber authenticates to OpenCode.

Relative paths start at the directory containing the configuration file, regardless of the launch directory. Existing
absolute paths still work. The example resolves to `/run/openchamber-rooms/rooms.sock`,
`/var/lib/openchamber-rooms/rooms.sqlite3`, the adjacent password file and `/srv/openchamber-rooms/main/specs`. Choose
an existing spec directory inside the session directory. For a relocatable checkout you can use `../main/specs` next to
the configuration directory. Keep the host socket mapping and systemd write paths aligned with the resolved locations;
those OS settings require concrete paths.

## Checking and starting

Run as the configured owner (for example, `room1`), with the chosen socket access group as the process's effective
group:

```bash
./roomsctl check --config /etc/openchamber-rooms/rooms.json
./roomsctl serve --config /etc/openchamber-rooms/rooms.json
```

The systemd example sets this group through `Group=`. For a manual start, arrange the same effective group before
running these commands.

The service recreates its runtime directory on startup. Replace its example spec directory in `ReadWritePaths=` with
every configured spec root; `ProtectSystem=strict` otherwise prevents saves. Ensure those directories already exist and
the owner can write them.

Closing a room preserves its session and history. Reopening retains the owner but removes collaborator access; invite
collaborators again explicitly.

The server requires Linux, configured users, existing project roots and a protected upstream. It uses `SO_PEERCRED`;
it does not trust a username sent by the browser.

## Upgrade and rollback

Close the rooms, stop Rooms, preserve `rooms.sqlite3`, replace the package, and run `check` again. To roll back, restore
the previous package and verify that the OpenChamber session remains available. Do not automatically delete sessions,
specs, or credentials.
