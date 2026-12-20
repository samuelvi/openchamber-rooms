# Administration

This guide applies to the prototype. Validation against a real OpenCode server remains pending for P0.

## Account and group names

Names are deployment choices, not application requirements. This guide and the example configuration use:

- `room1`: the Linux owner account that runs Rooms and owns the shared OpenCode sessions. This is an account name, not a room ID.
- `user1` and `user2`: collaborator accounts, each running their own OpenChamber Web instance.
- `room-members`: the dedicated Linux group allowed to access the Rooms socket.

Replace these examples with your own existing accounts and chosen group. Keep `owner`, `members`, and project paths in `config.example.json` consistent with your deployment. Set `User=` and `Group=` in `deploy/openchamber-rooms.service` to the chosen owner and socket access group. The group is an operating-system setting, not a JSON configuration field.

## Preparation

On Linux, create a dedicated group and grant socket access only to participating accounts. The following example assumes the three user accounts already exist:

```bash
sudo groupadd --system room-members
sudo usermod --append --groups room-members room1
sudo usermod --append --groups room-members user1
sudo usermod --append --groups room-members user2
sudo install --directory --owner room1 --group room-members --mode 0750 \
  /run/openchamber-rooms /var/lib/openchamber-rooms /etc/openchamber-rooms
```

Store the OpenCode password in a file readable only by the owner:

```bash
sudo install --owner room1 --group room-members --mode 0600 /dev/null \
  /etc/openchamber-rooms/opencode.password
```

Edit a copy of [`config.example.json`](../config.example.json). Do not store credentials in the repository.

## Checking and starting

Run as the configured owner (for example, `room1`), with the chosen socket access group as the process's effective group:

```bash
./roomsctl check --config /etc/openchamber-rooms/rooms.json
./roomsctl serve --config /etc/openchamber-rooms/rooms.json
```

The systemd example sets this group through `Group=`. For a manual start, arrange the same effective group before running these commands.

The server requires Linux, configured users, existing project roots, and a private password file. It uses `SO_PEERCRED`; it does not trust a username sent by the browser.

## Upgrade and rollback

Close the rooms, stop Rooms, preserve `rooms.sqlite3`, replace the package, and run `check` again. To roll back, restore the previous package and verify that the OpenChamber session remains available. Do not automatically delete sessions, specs, or credentials.
