# Ticker validation checklist

Use this checklist for each build. Start with the offline checks while travelling.
When the hardware is available, try the short strap and watch tests before a full run.
The first outdoor test needs only the strap, the watch's native activity recorder
and the original FIT file. The watch bridge can be validated separately.

**Status key** — Automated checks run on synthetic data. Unchecked boxes below
are pending hands-on trials. Mark a trial complete only after recording its build,
environment and result in the [run log](#run-log). Keep failures open with a
reproduction and add a regression test when practical.

## Set up a safe trial

1. [Install from the checkout](../README.md). Record the build with `git rev-parse --short HEAD`.
   Note OS, local time zone, app version, watch and strap firmware, and whether
   the watch uses optical HR or relays an external strap.
2. Leave `HRM_SOURCE`, `HRM_DEVICE_ADDRESS` and remote server overrides unset for
   the offline tests. Use a fresh directory for each command below.
3. For hands-on tests use `ticker --db field-test/preview.sqlite3 --port 0`
   with a new directory. Only connect accounts you intend to test. They may
   contact the vendor and store credentials in the OS keyring.
4. Back up an existing database before trying an upgrade. Test recovery on a copy.
   Keep real FIT files, health data, coordinates, credentials, pairing tokens and
   device IDs out of issues, screenshots and this log.

## Automated checks

Run from a full Git checkout with the [development dependencies](build-and-release.md#run-the-tests).
The first three commands create independent databases. The desktop demo is disposable.

```sh
python -m ticker.simulator --dual lab-pair
python -m ticker.simulator --replay lab-fit
python -m ticker.simulator lab-steps
python -m ticker.db.schema_snapshot --check
python -m pytest -q
python -m ticker.app.main --smoke-test smoke.json
```

Inspect a replay with `ticker --db lab-fit/demo.sqlite3 --port 0`. Substitute
`lab-pair` or `lab-steps` for the other fixtures. See [device lab](device-lab.md)
for command options, expected gaps and custom virtual devices.

| ID | Scenario | Expected evidence | Regression coverage |
| --- | --- | --- | --- |
| A01 | Five minutes with two virtual inputs | Two recordings, one activity, lap at 75 s on both. Strap has 290 HR samples and RR intervals. Watch has 300 HR samples. | [Paired replay](../tests/test_workout_insights.py) |
| A02 | Lose the strap at seconds 60–69 | Unified has 300 seconds, 10 from the watch. Compare has 290 pairs and 10 unmatched watch seconds. Estimated lag is +2 s. | [Recorder pipeline](../tests/test_recorder_pipeline.py) |
| A03 | Import the same virtual FIT twice, plus mock Connect | One FIT session with 300 HR readings and 870 m. A separate 300-point cloud stream has unknown recorder. The matching file previews 300 GPS points. | [FIT and route checks](../tests/test_workout_insights.py) |
| A04 | Watch and export both report 810 steps | Unified returns 810. A partial overlap contributes no estimated steps. A measured zero differs from a missing day. | [Device views](../tests/test_device_lab.py) and [intervals](../tests/test_recorder_pipeline.py) |
| A05 | Compare same-second readings and a repeated local hour | One sample per recorder per UTC second in Compare. Raw counts preserve all readings. The five-minute run stays on one local day across the Seattle clock change. | [Daily reports](../tests/test_workout_insights.py) |
| A06 | Change contexts, aliases, devices and sources | Preferences survive reopening. Two explicitly linked routes cannot be compared as independent devices. Unknown sources and stage labels remain distinct. | [Preferences and sleep](../tests/test_recorder_pipeline.py) |
| A07 | Review overlaps including a recording outside the page | Dismissal survives reopening and regrouping. Restore and ungroup preserve originals. A recorder can join a given activity only once. Short overlaps, open sessions and sleep are excluded. | [Review tests](../tests/test_workout_insights.py) |
| A08 | Pause, resume, lap, switch sender and reconnect | Paused samples stay out of both logs. A new sender cannot silently take over an active recording. | [Controls](../tests/test_workout_insights.py), [HTTP](../tests/test_http_source.py) and [paired loopback](../tests/test_app_runtime.py) |
| A09 | Upgrade and recover | A v5 backup retains v5 data. Schema 6 preserves choices. Recovery closes unfinished manual streams and leaves unrelated sessions alone. | [Migration](../tests/test_workout_insights.py), [recovery](../tests/test_recorder_pipeline.py) and [restore](../tests/test_backup.py) |
| A10 | Offline demo and desktop controls | Both reports, the route, dismiss and restore, and a paired recording work without personal data. Six-screen smoke report says `ok`. | [Desktop tests](../tests/test_desktop.py) |
| A11 | Read a saved view through the desktop and MCP | Same fallback counts before plot reduction. Raw CSV contains attached HR only. Read-only requests cannot modify the database. | [MCP round trip](../tests/test_recorder_pipeline.py), [export](../tests/test_device_lab.py) and [read tools](../tests/test_mcp_tools.py) |
| A12 | Provider fixtures, failed sync and recovery | Parsers retain timestamps and units. Retry resumes from the last successful window. | [Imports](../tests/test_importer.py) and [scheduler](../tests/test_pull_scheduler.py) |

## Desktop walkthrough

- [ ] **D01 · First run.** Open an empty trial database. Check the connection, import and sample-workout actions. No readings should appear as zeros. Close and reopen without a sensor.
- [ ] **D02 · Offline demo.** Start `ticker --demo`. In **Overview**, reproduce A02. In **Daily insights**, choose Resting heart rate and then Steps. Expect 28 observed resting-HR days and 29 step days including one zero. Today's partial data never contributes to the baseline.
- [ ] **D03 · Practice recording.** Choose **Virtual strap + watch**. Start, pause, resume, lap and stop. Browse other pages during recording. Inspect both saved traces. Close the demo and confirm the regular database and settings remain unchanged.
- [ ] **D04 · Exports.** Save a chart PNG. Export the FIT recording as raw CSV and count 300 data rows, then the strap and count 290. Reuse a CSV filename and check overwrite protection. Try the default bounded export for a longer workout.
- [ ] **D05 · Appearance.** Try System, Light and Dark, keyboard navigation, screen reader names, high DPI and a small window. Check chart labels, visible focus, scrolling and reachability of Stop and save.
- [ ] **D06 · Lifecycle.** Launch twice on the same database, then launch a separate directory with a different port. Check focus, tray behavior, close during recording, cancel, quit, restart and clean shutdown without a tray.

## Watch and strap

- [ ] **W01 · HRM 600 alone.** Wear the strap, select **Bluetooth sensor** and choose it explicitly. Record two minutes with a lap. Check the device label, plausible timestamps, HR and any RR packets supplied. Repeat with Bluetooth permission denied and then granted.
- [ ] **W02 · Forerunner 970 alone.** Turn off external HR inputs on the watch and enable HR broadcast. Select the watch as the Bluetooth sensor. Check that it has its own history. Repeat with a relayed strap and record the sensor source in the log. A recorder name alone cannot establish independent measurement.
- [ ] **W03 · Connect IQ.** Follow the [bridge build instructions](../connectiq/README.md). Compile for `fr970` using the installed device profile, run in Garmin's simulator, then sideload. Record SDK version and any build or permission errors. XML tests alone cannot validate the watch app.
- [ ] **W04 · Watch over HTTP.** On a trusted LAN, choose **Watch / HTTP**. Verify `/health`, set the displayed URL, token and stable Recorder ID, then send readings. A bad token must fail. Check correct-token recovery, phone relay, Wi-Fi, timeout and reconnect.
- [ ] **W05 · Shared phone.** Use two Recorder IDs behind one IP. Switch senders during a session. Ticker must warn and exclude the new watch until the original returns or the session ends. Stop and record the other watch separately. Verify two histories.
- [ ] **W06 · Pair.** Select the strap over BLE and **Strap + watch** with the HTTP watch. Start only after both connect. Compare solid and dashed traces, pause, resume and lap. Save once. Verify one activity, two original recordings and separate HR and RR streams.
- [ ] **W07 · Dropouts.** During a short trial, interrupt each input separately, then both. Restore the same devices. Verify independent gaps and markers. The active strap counter must never claim a watch reading. Unified fills only seconds that the fallback actually covers.
- [ ] **W08 · Watch limitations.** Check if the native Run activity can coexist with Ticker Bridge on this firmware. Record the outcome. Compare one- and two-second send intervals, battery change, phone range and reconnect delays. Use the native FIT workflow below if the watch only runs one app.

## First outdoor workout

- [ ] **R01 · Record a 5K.** Start Ticker with the strap and the watch's native GPS Run activity close together. Keep the recorder in range or note the time it goes out of range. Save both. Import the watch's original FIT in **Connections**. Check watch distance and timestamps against the watch summary.
- [ ] **R02 · Reconcile.** In History, check the suggested match when both endpoints are within two minutes and overlap covers at least 90% of the longer recording. Try **Keep separate**, restart, **Show dismissed matches**, link, ungroup and link again. Counts should change without removing either trace.
- [ ] **R03 · Add an import to a pair.** If W08 permits, repeat with paired live recording and a FIT import. Link the FIT to the existing activity. Expect three recordings in one activity. Reimport the same file and verify unchanged distance, count and raw HR.
- [ ] **R04 · Route privacy.** Preview the original FIT, then try a different workout, an indoor file without a route, and a missing file. Confirm a local route or a clear explanation. No tile requests, GPS observations or route in the HR CSV. Distance remains after moving the file.
- [ ] **R05 · False match.** Record two consecutive short activities, two with only partial overlap and a sleep crossing a workout. None should auto-link. Check offset signs on an intentionally late start. Compare a noisy or sparse signal and expect an unavailable lag if evidence is insufficient.

## Daily data and accounts

- [ ] **S01 · Priorities.** Remember strap then watch for workout HR, and a different device outside workouts. Reopen Ticker. Check **Trends**, **Daily insights**, **Data quality** and MCP with the same time window and context. Compare with raw source views. Untagged cloud readings stay outside the workout filter.
- [ ] **S02 · Watch imports.** Import Garmin export ZIP, an original FIT and Apple Health XML or ZIP. Repeat imports, including an unreadable file. Check idempotency, visible errors and isolation of two devices sharing a display name. Try assigning and clearing a physical-device alias.
- [ ] **S03 · Garmin Connect.** If using the optional unofficial connector, test sign-in, verification code, cancellation and retry. Compare overnight sleep, HRV, resting HR, daily steps and stress with the provider. Verify file and synced sources stay distinguishable.
- [ ] **S04 · Oura and Fitbit.** Repeat for each available account. Test OAuth allow, deny, missing scopes, expiry, reconnect, sync and disconnect. Check the OS keyring and that diagnostic output omits credentials. Record unavailable accounts as skipped.
- [ ] **S05 · Missing and overlapping days.** Compare sparse readings, zero steps, overlapping intervals, sleep across midnight, naps and a missing night. Confirm no invented data. The baseline needs seven observed earlier days in the preceding four weeks within the requested range.
- [ ] **S06 · Travel.** View the same fixture with `TICKER_TZ=Asia/Kolkata` and `TICKER_TZ=America/Los_Angeles` on separate launches. Check local midnight, both DST transitions and the Fitbit account zone. UTC instants must stay fixed. Compare equivalent windows before drawing conclusions.
- [ ] **S07 · Interruption.** Go offline during sync or import, restart, retry and check history for missing or doubled rows. Verify a blocked provider leaves live recording and other accounts usable. Check backfill and provider edits after a day.

## Recovery, privacy and distribution

- [ ] **P01 · Recovery.** On a disposable copy, interrupt the process during paired recording after a write. Reopen once and again. Expect recovery markers, no open manual sessions, preserved committed data and no repeated recovery.
- [ ] **P02 · Backup.** Upgrade a copy of a v5 database. Verify the versioned backup, saved views, groups and counts. Use Settings to create a second backup and the [restore instructions](desktop-guide.md#back-up-and-upgrade) on a stopped test instance. Test an unwritable destination and a newer schema.
- [ ] **P03 · Integrations.** On disposable data check web and headless mode, loopback API, MCP over HTTP and stdio, local Ask, unavailable model, agent spool and replay, and optional Grafana. Check remote bind refusal without explicit opt-in and token. Use synthetic data for remote models.
- [ ] **P04 · Long run.** Record for an hour. Include suspend, resume and a network change. Check responsiveness, time gaps, writer errors, dropped observations and save latency. Record timings and data loss, even if the app recovers.
- [ ] **P05 · Distribution.** On Windows, macOS and Linux verify clean launch, upgrade, packaged demo, permissions, icons, update check, uninstall with database retained and applicable signatures, notarization, checksums and license notices. A CI build alone does not establish signed release readiness.

## Run log

Append a row per trial and platform. Use **Pass**, **Fail**, **Blocked** or
**Skipped**. Include the observed count or error and a link to a sanitized
issue for failures. Retest after a fix and retain the original row.
When a feature changes, update its expected result and linked regression test
in the same pull request.

| Date | Build / commit | ID | OS / zone | Device / firmware or fixture | Result | Expected vs observed / issue |
| --- | --- | --- | --- | --- | --- | --- |
| | | | | | | |
