# Commands

[Two Bells user guide](user-guide.md) · [Troubleshooting](troubleshooting.md)

`twobells <command> --help` lists every option, and `twobells --version` prints the version. On a Pi, the app is `/opt/twobells/venv/bin/twobells`; run it as the `twobells` user for commands that write to the store (`sudo -u twobells …`).

All commands except `demo` and `query` accept `--config FILE` and `--secrets FILE`. The default paths are `/etc/twobells/config.toml` and `/etc/twobells/secrets.env`. Both files are optional.

| Command | What it does | Options |
|---|---|---|
| `serve` | The web server: the settings at `/settings`, and the dashboard at `/` where its view is on. `twobells-web.service` runs it on a Pi, and the container in Docker. | `--install pi`, `docker` or `desktop` (the default): what it runs on. `--state-dir DIR`, `--host` (default all addresses on a Pi and in Docker, this computer only on a desktop), `--port`, the dashboard's (default 8090, or on a desktop the next free pair), `--settings-port`, the settings' (default the dashboard's plus one, 8091), `--lan` for every address, `--no-browser`. `--set-password` or `--reset-code`: see [Password and reset codes](password.md). |
| `fetch` | A Pi's internet work for its web server. `twobells-fetch.service` runs it; there's no need to run it yourself. | `--install pi`, the only install with one, and `--state-dir DIR`. |
| `run` | One tick of the board: check what's due, redraw if anything changed. `twobells.timer` runs it every minute. | `--png FILE` draws to a picture instead of the display. `--loop` keeps running, as the screen's service does; `--tick SECONDS` sets how often it ticks then (1 on a screen, 60 on e-paper). `--timings`, with `--loop` on a screen, logs how long each second's board took to make and to show, and any frames skipped (see [Logging the screen's timings](troubleshooting.md#logging-the-screens-timings)). |
| `timetable` | Builds the bus timetable for your stops from BODS, and the tram timetable for your tram stops from TfGM (see [Tram times](trams.md)), each if a build is due and a view that is on shows it (the board shows only the modes its display has room for; `--install` says which views are on when `[app] views` doesn't). With nothing to build (buses from TransportAPI, say) it says so and does nothing; London's stops, which are live, need none. `twobells-timetable.timer` runs it hourly. | `--force` builds each now, even within 6 hours of a failed build. `--install pi`, `docker` or `desktop` (the default): what it runs on; a Pi reads less of each bus timetable file, to fit its memory. |
| `probe train` or `probe bus` | One live call, to check the keys, station and stops. | `--stop LABEL=ATCO` (once per stop) asks those stops instead of the settings'. `--save DIR` keeps TransportAPI's raw answers. `--details` (trains only) adds coaches and calling points. |
| `probe td` | [Check train describer coverage](#train-describer-probe) on a development machine. | `--station CRS` adds a station. Repeat it for each extra station. |
| `route LINE` | Prints a `[bus.routes]` block for the screen's bus page. | `--stop LABEL` (needed), and `--noc CODE` or `--txc FILE`; see [The bus position page](displays.md#the-bus-position-page). |
| `setup discover` | Finds the bus companies serving your stops, builds their timetable, and prints the settings to add to `config.toml`. Needs `BODS_API_KEY`. | `--stop LABEL=ATCO` (needed, once per stop). `--routes` also builds a route strip for each line. |
| `demo` | Draws a sample board (a Glossop morning) to a picture, with no keys. | `--png FILE` (default `preview.png`), `--display` (default `inky`), `--theme sign`, `plain`, `tft` or `flap` (the TFT and split-flap looks, on a screen only), `--accent red` or `yellow`, `--notice` for a sample disruption notice, `--rain` for a sample rain warning (both together show side by side on a screen). |
| `emulate` | Runs the board against a panel drawn in your browser (see [The emulator](../CONTRIBUTING.md#the-emulator)). | `--demo` for sample data on a fast clock, `--fake-train` for fake trains and live buses, `--display`, `--accent red` or `yellow` (demo only), `--tick SECONDS`, `--port` (default 8780), `--no-browser`. |

`query`, left out of `twobells --help`, is for `install.sh` and `update.sh`: it prints which views are on (`views`), the display `config.toml` names (`display`), or whether a view that is on needs a timetable built (`needs-timetable`), from the settings in force, without reading any keys. It accepts `--config FILE`, `--state-dir DIR` and `--install pi` (the default), `docker` or `desktop`.

The Pi's logs, and the command that builds the bus and tram timetables now, are in [Looking after a Pi](pi.md#logs).

## Train describer probe

Run this from a checkout on a development machine. It downloads Network Rail's CORPUS and SMART reference files over HTTPS and writes only to the terminal. It uses the station and destination in the effective `[train]` settings (`crs` and `filter_crs`). The example adds Hadfield and Dinting to Glossop and Manchester Piccadilly.

Use a separate, private `secrets.env` outside the checkout (chmod 600). Put your [Network Rail open data](https://publicdatafeeds.networkrail.co.uk/) login email in `NROD_USERNAME` and password in `NROD_PASSWORD`, one `NAME=value` per line. The probe reads credentials only from the file named by `--secrets`. It ignores shell variables and saved keys.

```sh
mise run setup
mise exec -- twobells probe td --config examples/glossop.toml --secrets ~/secrets.env --station HDF --station DTG
```

For live traffic, install the optional client with `mise exec -- uv sync --locked --extra td`. Add all four Rail Data Marketplace TD subscription values to the same file and repeat the probe.

* `RDM_TD_BOOTSTRAP` is the supplied Confluent Cloud host ending in `.confluent.cloud:9092`, without a URL scheme.
* `RDM_TD_USERNAME`, `RDM_TD_PASSWORD` and `RDM_TD_GROUP` are the Kafka username, password and consumer group.

Each station lists its STANOX location numbers and matching [SMART steps](https://wiki.openraildata.com/index.php/Reference_data). A dash means a field is unavailable. With Kafka configured and at least one area found, the probe listens to the national `TD_ALL_SIG_AREA` topic over verified TLS for ten minutes from the latest offsets. It commits no offsets. It reports national record and rejection counts with a breakdown by reason, then counts all CA steps in each selected area and lists distinct train headcodes. An area can cover many stations. These counts cannot identify a particular departure. No usable national records means the sample failed.

The probe does not need a Darwin key. Rail Data Marketplace offers a separate [Live Departure Board staff feed](https://raildata.org.uk/dashboard/dataProduct/P-53613c24-0205-4d3b-919a-b338858e130e/documentation). The dashboard uses this feed to match the headcodes.

### Train markers on the Area map

On a desktop, install the optional client as above. The Docker image includes it. Keep your usual train key (`RDM_API_KEY`) and enable trains and either **Where it is** (board rows) or **Around here** (map) on the dashboard. Both settings also enable reports in the departure sheet. Supply the six Network Rail and Kafka values above and `RDM_STAFF_API_KEY` for the staff feed through the server's environment or private secrets file. Keep them out of config.toml. Restart the server. The layer stays off without the seven extra values. On Pi 4 and 5 models, add those seven values to the private `/etc/twobells/secrets.env` and restart `twobells-fetch.service`. Only fetch connects to the feeds. With trains and **Where it is** enabled on HDMI, fetch also works without a dashboard during the train polling windows. In that case it uses only the staff board's calls. Pi Zero, Pi 3 and unrecognised models leave the feeds off.

For example, from a checkout with the usual keys in `./secrets.env` and the seven extra values in `~/secrets.env`, run

```sh
mise exec -- uv run --no-sync --env-file ~/secrets.env twobells serve --config config.toml --secrets secrets.env
```

The dashboard checks up to ten departures once a minute, starting 20 minutes back to follow recent departures. It honours the destination filter. The optional `RDM_DETAILS_API_KEY` lets it use earlier calls from Service Details for trains approaching your station. A marker needs a matching headcode, station, direction of movement and time. The open map checks for updates every ten seconds. The service reads the last five minutes of signals on connection and commits no Kafka offsets.

A local HDMI renderer using the same store and station can read these reports while the dashboard runs. Enable **Where it is** on the screen. Its departure rows use the last reported station and time, reverting to Service Details after five minutes. E-paper does not read the reports.

Reference data supplied by Network Rail.

---

[Settings by hand](configuration.md) · [Looking after a Pi](pi.md) · [User guide](user-guide.md)
