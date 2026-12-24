# Backing up and moving

[Two Bells user guide](user-guide.md) · [Troubleshooting](troubleshooting.md)

How to back up the settings, keys and history, put them back, and move them to another machine. [Where things are kept](configuration.md#where-things-are-kept) says what the store is, and [Removing Two Bells](uninstall.md) how to take it off afterwards.

- [What to keep](#what-to-keep)
- [On a Pi](#on-a-pi)
- [In Docker](#in-docker)
- [On a desktop](#on-a-desktop)
- [Moving to another kind of install](#moving-to-another-kind-of-install)

## What to keep

The dashboard keeps [saved journeys](privacy.md#saved-journeys) and [reminders](privacy.md#reminders-in-this-browser) in the browser. A server backup excludes both. If you open the dashboard at a different address or port, the browser treats it as a different site.

Each install keeps its server data in one folder, its store: `/var/lib/twobells` on a Pi, `/data` (the `twobells-data` volume) in Docker, and on a desktop `~/Library/Application Support/twobells` on a Mac or `~/.local/state/twobells` on Linux. Back up the whole folder; the commands below do. In it:

| File | What it is | Mode |
|---|---|---|
| `settings.toml` | What the settings pages and the setup wizard saved | 0640 |
| `secrets.env` | The keys pasted in the settings. **Secret.** | 0600 |
| `web.json` | The settings password, as a hash. **Secret.** | 0600 |
| `sessions.json`, `form.key` | Who is signed in to the settings, and the key their forms are signed with | 0600 |
| `keytests.json` | How each key's last test went; never the key | 0600 |
| `history.sqlite3` | The punctuality history, with `history.sqlite3-wal` and `-shm` beside it, and any `.v1` or `.v2` copy | 0640 |
| `state.json` | The board's state between runs | 0640 |
| `bus-timetable.json`, `tram-timetable.json`, `bank-holidays.json` | Built or downloaded again by themselves if they are missing | 0640 |

The rest (lock files, reset codes, a build's progress) needn't be kept. Only `settings.toml`, `secrets.env`, `web.json` and the history can't be made again.

A backup holds your keys and the password's hash, so keep it where only you can read it. The commands below make it readable by you alone (0600).

Use a new archive name each time, in a private directory. Restore only your own trusted archives. Never unpack one over an existing store. Files absent from the backup would survive, including keys and SQLite side files. Keep the previous store until you have checked the settings, keys and history on the restored install. If anything fails, stop and put the previous store back before restarting.

Stop Two Bells before you back up or put back, so nothing writes to the store part way through. Put a backup back on the same release or a newer one: an older release may not read the history a newer one kept (see [Going back to an older release](configuration.md#going-back-to-an-older-release)).

## On a Pi

The store belongs to the services' user, `twobells`, with the folder 0750. `config.toml` and `secrets.env` in `/etc/twobells` belong to root, and `secrets.env` is 0600. One archive takes both folders, with their owners and modes. The app itself, in `/opt/twobells`, isn't backed up: installing the release puts it back.

**Back up:**

```bash
sudo systemctl stop twobells.timer twobells.service twobells-screen.service twobells-web.service \
  twobells-fetch.path twobells-fetch.service twobells-timetable.timer twobells-timetable.path \
  twobells-timetable.service &&
(umask 077; set -C; sudo tar -czf - -C / var/lib/twobells etc/twobells > ~/twobells-backup.tar.gz) &&
sudo reboot
```

The restart starts every service that was on. Copy `twobells-backup.tar.gz` off the Pi, to a computer of your own.

**Put it back**, on this Pi or a new one: first [install](install-pi.md) the same release or a newer one, which makes the `twobells` user. Then, with the backup in your home folder:

```bash
sudo systemctl stop twobells.timer twobells.service twobells-screen.service twobells-web.service \
  twobells-fetch.path twobells-fetch.service twobells-timetable.timer twobells-timetable.path \
  twobells-timetable.service &&
store=$(sudo mktemp -d /var/lib/twobells-restore.XXXXXXXX) &&
conf=$(sudo mktemp -d /etc/twobells-restore.XXXXXXXX) &&
sudo tar -xzf ~/twobells-backup.tar.gz -C "$store" var/lib/twobells &&
sudo tar -xzf ~/twobells-backup.tar.gz -C "$conf" etc/twobells &&
sudo test -d "$store/var/lib/twobells" &&
sudo test -d "$conf/etc/twobells" &&
printf 'Keep these paths for rollback: %s %s\n' "$store" "$conf" &&
sudo mv /var/lib/twobells "$store/previous" &&
sudo mv "$store/var/lib/twobells" /var/lib/twobells &&
sudo mv /etc/twobells "$conf/previous" &&
sudo mv "$conf/etc/twobells" /etc/twobells &&
sudo reboot
```

`tar`, run as root, puts back each file's owner and mode. Start the board as [Start the board](install-pi.md#start-the-board) says if it isn't on yet. On a new Pi with another name, the settings site's address changes, and you sign in again.

## In Docker

The store is the `twobells-data` volume, owned by the container's user, uid 10001, with the folder 0700. The commands below run `tar` in a throwaway container from the image you run, as that user, with no network.

**Back up**, in a folder of your own:

```bash
IMAGE="$(docker inspect --format '{{.Config.Image}}' twobells)" &&
volume="$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}' twobells)" &&
test -n "$volume" &&
docker stop twobells &&
(umask 077; set -C; docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --user 10001:10001 -v "$volume:/data:ro" --entrypoint tar "$IMAGE" -czf - -C /data . \
  > twobells-backup.tar.gz)
docker start twobells
```

Keep your compose file, and `secrets.env` and `config.toml` if you have them, with it.

**Put it back** into a fresh volume. Use the same release or a newer one. Keep the old volume intact.

```bash
IMAGE="$(docker inspect --format '{{.Config.Image}}' twobells)" &&
docker stop twobells &&
restored=$(docker volume create) &&
printf 'New volume: %s\n' "$restored" &&
docker run --rm -i --network none --read-only --cap-drop ALL --security-opt no-new-privileges:true \
  --user 10001:10001 -v "$restored:/data" --entrypoint tar "$IMAGE" -xzf - -C /data \
  < twobells-backup.tar.gz
```

Only after a successful extraction, set the Compose volume under `volumes.data` to `external: true` and its `name` to the printed volume name. Recreate the container with `docker compose up -d` using your usual Compose file. To roll back, restore the original volume definition and recreate again. On a new host without a container, set `IMAGE` to the image you pulled and skip the inspect and stop commands.

**A folder in place of the volume** (on Unraid, say): back up the folder itself, as root, so its owner, 10001, is kept: `(umask 077; set -C; tar -czf - -C /mnt/user/appdata twobells > twobells-backup.tar.gz)`. With the container stopped, unpack as root into a fresh directory made by `mktemp -d /mnt/user/appdata/restore.XXXXXXXX`. Point the container's /data mapping at the extracted twobells folder. Keep the old mapping for rollback.

## On a desktop

The store is yours, with the folder 0700. Stop Two Bells first: Ctrl-C in its Terminal window, or if it starts at login, `launchctl bootout "gui/$(id -u)/uk.twobells.serve"` on a Mac or `systemctl --user stop twobells.service` on Linux.

**Back up**, on a Mac:

```bash
(umask 077; set -C; tar -czf - -C ~/Library/"Application Support" twobells > ~/twobells-backup.tar.gz)
```

On Linux:

```bash
(umask 077; set -C; tar -czf - -C "${XDG_STATE_HOME:-$HOME/.local/state}" twobells > ~/twobells-backup.tar.gz)
```

**Put it back** with Two Bells stopped. Set `parent="$HOME/Library/Application Support"` on a Mac or `parent="${XDG_STATE_HOME:-$HOME/.local/state}"` on Linux.

```bash
mkdir -p "$parent" &&
stage=$(mktemp -d "$parent/restore.XXXXXXXX") &&
tar -xzf ~/twobells-backup.tar.gz -C "$stage" &&
test -d "$stage/twobells" &&
printf 'Rollback directory: %s\n' "$stage" &&
{ test ! -e "$parent/twobells" || mv "$parent/twobells" "$stage/previous"; } &&
mv "$stage/twobells" "$parent/twobells"
```

Keep any `config.toml` and `secrets.env` of your own with it, and the `--state-dir` folder in place of these if you use one.

Then start it again: `twobells serve`, or `launchctl bootstrap "gui/$(id -u)" ~/Library/LaunchAgents/uk.twobells.serve.plist` on a Mac, or `systemctl --user start twobells.service` on Linux.

## Moving to another kind of install

The store is the same on every install, so the same files move from a desktop to a Pi, say, or from a Pi to Docker. Take only what can't be made again: `settings.toml`, `secrets.env`, `web.json` and every `history.sqlite3` file. Leave `sessions.json` and `form.key` behind: the new install has another address, so everyone signs in again anyway. The timetables are built again on the new install.

Copy them into the new store with the new install stopped, owned by its user, with the modes in [What to keep](#what-to-keep). On a Pi, with the files in the current folder, the services stopped as above and an empty store directory (move the previous one aside first):

```bash
sudo install -o twobells -g twobells -m 600 secrets.env web.json /var/lib/twobells/
sudo install -o twobells -g twobells -m 640 settings.toml history.sqlite3* /var/lib/twobells/
sudo reboot
```

Into Docker, put them in an archive of their own, then put it back with the commands in [In Docker](#in-docker):

```bash
(umask 077; set -C; tar -czf - settings.toml secrets.env web.json history.sqlite3* > twobells-backup.tar.gz)
```

Each view's settings come with them. An install leaves off a view it can't run (Docker and a desktop run only the dashboard), and on a Pi **Views** on the [General page](settings.md#general) turns the board on.

---

[Settings by hand](configuration.md) · [Removing Two Bells](uninstall.md) · [User guide](user-guide.md)
