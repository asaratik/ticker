# Using Ticker

[Install Ticker](../README.md) and run `ticker` for the native app. A second launch
on the same database brings its window forward. Close the window to quit or,
where a tray icon is available, keep syncing in the background.

For a clean trial, use a fresh directory with `ticker --db trial/preview.sqlite3 --port 0`.
Ticker keeps settings beside the database. The [offline demo](device-lab.md) uses disposable data instead.

## Record a strap and watch

Live recording starts off. Choose an input on **Live recording**.

| Input | Setup |
| --- | --- |
| Bluetooth sensor | Wear the strap, or enable heart-rate broadcast on a watch. Use **Choose Bluetooth device** to select the BLE Heart Rate Service or enter its address. |
| Watch / HTTP | Configure [Ticker Bridge](../connectiq/README.md) with the displayed URL, pairing token and a unique Recorder ID. Use a trusted private network. |
| Strap + watch | Select the Bluetooth strap first, then choose this mode and connect the HTTP watch. Start becomes available when both inputs can record. |

A watch broadcasting over Bluetooth uses the same input as a strap. Recording
two devices together requires one Bluetooth input and one HTTP input. Try the
[Forerunner 970 field checks](validation.md) before relying on the watch app.

Start a named recording. The solid line and main counters follow the strap,
and the dashed line follows the watch. Pause, resume and lap apply to both.
A dropout leaves a gap in that recording while the other continues. Stop
and save before changing recorders. Ticker computes HRV from RR intervals
when a device supplies them.

## Pick the readings to use

In **Overview → Trends**, choose Heart rate or Steps, then **Unified**.
Set the primary and fallback recorders and select **Remember view**. Save
separate rules for **Workouts**, **Outside workouts** or **All readings**.
**Daily insights** uses the saved rule for the selected context. **Data quality**
shows what each recorder contributed. Use **By device** for a single recorder
or **Compare** for side-by-side traces. See the [selection rules](device-lab.md).

Recordings started together already count as one activity. In **History**, review
other possible matches and choose to link or keep them separate. You can undo
either decision. Select an imported workout and choose **Preview GPS route**
to draw its track from the original `.fit` file (up to 16 MiB). For an archive,
extract the matching FIT file first. Distance remains available without the file
if the watch recorded it. Route coordinates stay in the original file.

## Connect accounts and import files

### Oura

Create an OAuth application at <https://cloud.ouraring.com/user/applications>
and register `http://127.0.0.1:8478/callback` as its redirect URI. Under
**Connections** → **Connect Oura**, enter its client id and secret, then approve the
requested access on Oura's website in your browser. These are credentials
from your own API application, not your Oura account password. Ticker uses
PKCE to protect the browser redirect. The refresh token and application credentials go
into the OS keyring — Credential Manager on Windows, Keychain on macOS,
Secret Service on Linux — and the database stores only the *name* of the
keyring entry. Oura retired personal access tokens in December 2025, so Ticker
uses the supported authorization-code flow. Syncing starts after approval.

| Metric | From |
|---|---|
| `heart_rate_bpm` | `heartrate`, point samples |
| `spo2_pct` | `daily_spo2`, one average per day |
| `steps`, `active_energy_kcal` | `daily_activity`, daily totals |
| `sleep_duration_s` | `sleep`, one figure per sleep period |
| `sleep_stage` | `sleep`, a five-minute block per phase |

Sleep periods also become sessions, next to the ones you record yourself.

### Fitbit

Fitbit needs an application of your own: register one at
<https://dev.fitbit.com>, set `TICKER_FITBIT_CLIENT_ID` (a client id is not
a secret), and restart Ticker. Then **Connections** → **Connect Fitbit**
opens Fitbit's sign-in; approve it and Ticker catches the
redirect on a loopback port, exchanges the code with PKCE, and keeps the
tokens in the keyring. The redirect comes back to the machine Ticker runs
on, so connect Fitbit from a browser on that machine.

| Metric | From |
|---|---|
| `heart_rate_bpm` | intraday series, one point per minute |
| `steps`, `active_energy_kcal` | the daily activity summary |
| `sleep_stage`, `sleep_duration_s` | sleep logs |
| `spo2_pct`, `respiratory_rate_bpm` | the SpO2 and breathing-rate series |
| `skin_temp_delta_c` | nightly relative skin temperature |
| `weight_kg`, `body_fat_pct` | weight logs |

Two things worth knowing. **Set `TICKER_FITBIT_TZ`** to the IANA zone your
Fitbit account reports in (`America/New_York`, say): Fitbit answers with
local wall-clock times carrying no offset, so this is what makes them
interpretable. It defaults to your OS zone when that resolves to a real IANA
name, and to UTC when it does not, which will visibly misplace things rather
than quietly misplace them. And **intraday heart rate needs Fitbit to
approve your application** — until they do, that one metric returns a
permission error while everything else works. Fitbit rate limits to 150
requests per hour, and the daily endpoints spend one request per day, so
backfilling a year takes a while.

### Garmin

Choose any combination of live readings, file imports and account sync.

**Live**, as above: Broadcast Heart Rate over Bluetooth, or the Connect IQ
app over Wi-Fi.

**Garmin Connect sign-in**, for everything the watch syncs to Garmin: sleep,
HRV, resting heart rate, stress, Body Battery, steps, SpO2, breathing rate
and all-day heart rate, every 15 minutes like Oura. Garmin's official
browser-based OAuth is available through its business-only Developer Program;
Ticker's personal connector cannot use it. The optional sign-in here is
**unofficial**: it sends your Garmin email, password and any verification code
to Garmin through the community
[garminconnect](https://github.com/cyberjunky/python-garminconnect) library.
It can break when Garmin changes its login. Ticker uses the password for that
sign-in only and stores the resulting session, not the password, in the OS
keyring. If you do not want to enter a password in Ticker, use Garmin's data
export instead. On a box with no browser, `python -m ticker.auth.setup add
garmin` offers the same unofficial sign-in at a terminal.

**Garmin's files**, official, and immune to login changes: request your
data at <https://www.garmin.com/en-US/account/datamanagement/exportdata/>
and import the zip Garmin emails you — or `.fit` files from the watch's
`GARMIN` folder, or Garmin Connect's *Export Original* — under **Connections** →
**Import Apple Health / FIT**, or with `ticker import garmin.zip`.

| From | You get |
|---|---|
| Workout `.fit` files, and every activity in the export | Sessions, distance when recorded, heart rate, RR intervals and derived HRV |
| Monitoring `.fit` files | All-day heart rate |
| Sleep `.fit` files | Sleep stages: awake, light, deep, REM |
| The export's `sleepData.json` | Each night's window and time asleep |
| The export's `UDSFile` daily summaries | Steps, active energy, resting heart rate, average stress |

Garmin documents none of the archive's JSON, so the import summary names
any file it found but couldn't read — if yours does, that's worth an issue.
Files land as their own source, "Garmin files", apart from a signed-in
account, so a day both report is shown side by side rather than added
together.

### Apple Health

No API exists, so this one is a file: on your iPhone, Health → your picture
→ *Export All Health Data*, copy `export.zip` to this computer, and give its
path under **Connect** → **Import a file** — or run `ticker import
export.zip`. The zip is read in place and parsed as a stream; exports run
past a gigabyte. Importing a later export that overlaps an earlier one is
the expected way to use it and duplicates nothing.

Two things Apple records are deliberately *not* imported: HRV, because Apple
measures SDNN and the strap measures RMSSD and mixing them in one series
would corrupt both, and wrist temperature, because Apple's is absolute while
the metric here is a deviation from baseline. Anything in a unit the
importer doesn't recognise is skipped and counted rather than assumed.

### How syncing behaves

Each cloud account wakes every 15 minutes and asks for everything since its
last watermark, minus a 24-hour overlap. The overlap is deliberate: vendors
amend recent data after the fact — a sleep score gets rewritten hours later
— and re-fetching is free because the unique index turns an unchanged row
into a no-op and an amended one into an update. A window that fails leaves
the watermark where it was, so the next run re-fetches rather than skipping.
On a fresh account it also walks backwards 30 days at a time to fill in
history, at lower priority than the live window, resuming where it left off.

**Sync** in Connections (or `POST /api/sync/{id}`) starts a cycle at once
instead of waiting out the 15 minutes — though never inside a vendor's
rate-limit back-off. An account connected while Ticker runs starts syncing
immediately, and daily rollups are rebuilt every few minutes over whatever
changed. `ticker sync --once` runs a single cycle without the app, for cron
or Task Scheduler.

## Back up and upgrade

Native **Settings** creates a verified SQLite backup without overwriting
existing files, and checks for updates only when you ask. The optional browser
UI's **Backup and support** card additionally downloads diagnostics
without recordings, credential references, device identifiers, or local file
paths. The command-line equivalents are:

```
ticker backup create
ticker backup create D:\safe\ticker.sqlite3
ticker backup restore D:\safe\ticker.sqlite3
```

Stop Ticker before restoring. Restore first preserves the current database as
a timestamped snapshot. Ticker refuses to open a database created by a newer
schema, preventing an older binary from silently damaging it.

### Upgrading from an earlier version

Schema 6 adds workout match decisions and distance. Ticker takes a versioned backup before upgrading an existing database. Keep it if you need to return to the older build.

**From 0.2**, the separate programs are now one app:

| Before | Now |
|---|---|
| The Tk window (`ticker`, `python -m ticker.ui.app`) | `ticker` — one native window |
| `ticker-setup add oura` / `add fitbit` | **Connections** in the app |
| `ticker-import apple_health FILE` | **Connections** → Apple Health, or `ticker import FILE` |
| `ticker-sync` | Runs inside `ticker`; `ticker sync --once` for cron |
| `ticker-server` | `ticker --headless` |
| `ticker-mcp` | `ticker mcp` |
| `ticker-agent`, `ticker-rollup`, `ticker-backfill` | `ticker agent`, `ticker rollup`, `ticker backfill` |

Update agent configs that named `ticker-mcp`. The live source is now chosen
in Live recording and is off until you choose; `HRM_SOURCE` still pins it. On a
box with no browser, `python -m ticker.auth.setup add oura` still connects
an account from a terminal.

**From v1**, the first run migrates the database in place to the
multi-source schema. It copies the file to `hrm_data.sqlite3.v1.bak` first
and verifies the migrated data against the original — matching row counts,
time bounds and mean heart rate — before committing; if that check fails the
whole migration rolls back. The old tables are kept as `sessions_v1` and
`samples_v1`. There is no downgrade path, which is what the `.bak` is for.

## Commands

| Command | What it does |
|---|---|
| `ticker` | Start Ticker's native desktop window |
| `ticker --demo` | Try the offline demo with a temporary database |
| `ticker --web` | Use the optional browser interface |
| `ticker --headless` | Start services without any UI — a server, a login item |
| `ticker mcp` | MCP over stdio: what an agent launches (`--compact` for small models) |
| `ticker ask "QUESTION"` | Ask your data from the terminal, answered by a local model |
| `ticker status` | What's connected and how fresh, in the terminal (`--json` too) |
| `ticker import FILE` | Import an Apple Health or Garmin export, or a `.fit` file, without the UI |
| `ticker agent` | Stream a strap to a Ticker on another machine |
| `ticker sync --once` | One cloud sync without the app, for cron |
| `ticker rollup`, `ticker backfill` | Maintenance |

`ticker-app` is the same app from a launcher with no terminal behind it —
what to put in a Start menu or login item.

### Keeping it running

Sync and live recording require a running process. [MCP clients](using-agents.md) can read the file even when Ticker is closed. Use your OS login settings for automatic startup.

- **Windows**: a Task Scheduler task "At log on" running `ticker-app`, or a
  shortcut to it in `shell:startup`.
- **macOS**: the packaged `Ticker.app` in Login Items.
- **Linux**: a systemd user unit —

  ```ini
  # ~/.config/systemd/user/ticker.service
  [Unit]
  Description=Ticker

  [Service]
  ExecStart=%h/.local/bin/ticker --headless
  Restart=on-failure

  [Install]
  WantedBy=default.target
  ```

  then `systemctl --user enable --now ticker`.

## Troubleshooting

- Strap or watch won't connect over Bluetooth: most allow only one or two
  simultaneous connections, so check it isn't already paired with Garmin
  Connect, Zwift, a phone, etc. A strap also has to be on skin — a lot of
  them sleep otherwise.
- "Could not listen on ... permission denied" on Windows, on a port nothing
  is using: Hyper-V and WSL reserve whole blocks of ports at boot, and
  binding inside one fails as a permission error rather than "in use".
  `netsh interface ipv4 show excludedportrange protocol=tcp` lists them; pick
  a `TICKER_API_PORT` or `HRM_HTTP_PORT` outside.
- Nothing arrives from the watch: check `http://<pc-ip>:8476/health` from a
  browser first. If that fails the watch was never getting through either,
  and it's a firewall or wrong-IP problem on this end. Windows will prompt to
  allow Python through the firewall the first time the watch source starts;
  if that got dismissed, add a rule for TCP 8476 on private networks.

- If the native app fails to open, inspect `ticker.log` beside the database.
  To use the browser interface, start `ticker --web` and open <http://127.0.0.1:8477>.
- For direct watch requests, check the pairing token and `device_id`. A LAN listener
  rejects unauthenticated readings. Plain HTTP sends data and tokens unencrypted.
- Ticker has no direct ANT+ input. Use a Bluetooth-compatible sensor or import a FIT activity.

See [server settings](server-and-settings.md) for file locations, ports and access controls.
