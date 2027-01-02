# Ticker device lab

Run `ticker --demo` or choose **File → Explore sample workout** to open
the offline demo. On **Live recording**, choose **Virtual strap + watch**.
Try pause, resume and lap, then stop to inspect both recordings in History.
Closing the demo removes its temporary directory. Exported files remain
where you saved them. This mode starts no API server or cloud connections.

For a persistent replay and MCP access, use a checkout with the normal
desktop dependencies installed. Each run requires a new directory. The simulator does not
open the normal database, sign into an account, start a web server, or use a
Bluetooth radio.

    python -m ticker.simulator --replay ticker-lab
    python -m ticker.app.main --db ticker-lab/demo.sqlite3 --port 0

The first command runs a five-minute workout without waiting five minutes.
A virtual strap sends status and sample messages through LiveMonitor and
SessionLogger. A watch fixture passes twice through the FIT importer. A mock
day response passes through the Garmin heart-rate parser and normalizer.
The generated `virtual.fit` includes a checksum, a synthetic GPS track and
870 metres of distance for a five-minute run. In History, select the FIT
recording and choose **Preview GPS route**. Use this file if prompted.
The simulator exercises the data path without a physical radio or vendor account.

The replay saves a recorder order and groups the two sessions. It then reopens
the file and checks the result with the same tool used by MCP. The desktop
should restore the Unified trend automatically. In History there are two
recordings linked to one activity. Raw export contains only attached samples.

| Check | Expected |
| --- | --- |
| Strap | 290 samples with a ten-second dropout |
| FIT import | 300 samples in one recording, including after reimport |
| Mock Connect | 300 samples with unknown recorder |
| Unified | 300 seconds with 10 watch fallbacks |
| Compare strap to FIT | 290 paired seconds, 10 unmatched watch seconds, estimated lag +2 s |

## Record two virtual devices together

    python -m ticker.simulator --dual ticker-pair
    python -m ticker.app.main --db ticker-pair/demo.sqlite3 --port 0

This run starts two queues through the live recording coordinator. Each has
a separate session logger. The strap contributes heart rate and RR intervals.
The watch contributes heart rate. Both get a lap marker at 75 seconds.
The default five-minute run checks two recordings, one activity, 290 strap
samples and ten seconds filled by the watch. The watch keeps recording when
the strap drops out. No Bluetooth or HTTP listener is needed for the replay.
Opening a database in the regular app starts its normal services. Leave
`HRM_SOURCE` unset for the lab.

## Configure your own views

On Overview, select a metric, then By device, Unified or Compare. In Unified,
choose primary, secondary and optionally a third route. Choose the context
and press **Remember view**. Workouts include records attached to workout
or manual sessions. Outside workouts includes untagged rows, even if their
timestamps coincide with a workout. This filter describes known associations.
It cannot identify exercise from an untagged cloud stream.

Use **Name physical device** on the primary recorder to identify routes that
recorded the same physical device. Reuse a name to link, clear to unlink.
Comparison rejects two routes with the same explicit alias. A watch can relay
an external sensor. Neither matching values nor the recorder identity proves
which sensor measured the signal. Unknown recorders remain source-specific.

For Watch / HTTP, set a distinct **Recorder ID** on every Ticker Bridge
watch. Custom clients can send the optional `device_id` in either a GET
query or a JSON POST to `/hr`. Without this field Ticker uses the sender IP,
so watches behind one phone or gateway can be indistinguishable. A name like
“Garmin watch” is only a display label. Recorder IDs are caller-supplied
and cannot verify hardware identity. A paired recording can use one Bluetooth
source and one HTTP source together. Each accepts one recorder at a time.
Stop and save before switching to another watch.

History suggests completed workouts and manual sessions from distinct routes
when the starts and ends differ by at most two minutes and the overlap
covers at least 90% of the longer duration. **Review possible matches**
lets you link the recordings or **Keep separate**. **Show dismissed matches**
restores suggestions. If a recording joins an activity, prior dismissals still
apply to the whole activity. You can attach an import from a different
recorder route to an existing activity.
Use **Ungroup recordings** to undo the link. All raw recordings remain
available for inspection and export. Starting both live inputs together
explicitly links that pair.

Live recording keeps showing HR during a pause, but excludes paused readings
and paused time from the live counters. Lap, pause and resume markers persist.
If the connected address changes, reconnect the original or stop and save.
At the next exclusive runtime startup, the app closes interrupted manual
stream sessions at the last stored observation plus one millisecond, or
the start for empty recordings. This recovers committed data only. Session
bounds in History represent wall time. Events include active elapsed seconds.

## Additional simulation

    python -m ticker.simulator ticker-steps
    python -m ticker.app.main --db ticker-steps/demo.sqlite3 --port 0

This direct writer fixture has a strap, watch and duplicate watch export.
Choose Steps and Unified for 810 steps counted once. Use the Python API to
create other gaps, biases, delays and per-interval step totals.

    from datetime import datetime, timezone
    from ticker.simulator import VirtualDevice, simulate

    simulate("gap-example", start=datetime(2026, 11, 1, 15, tzinfo=timezone.utc),
             seconds=120, devices=[
                 VirtualDevice("A", gaps=((20, 40),)),
                 VirtualDevice("B", bias=-3, lag=2, gaps=((30, 50),)),
             ])

## Daily insights and data quality

**Daily insights** covers 30 local calendar days. The demo contains 28
resting-heart-rate days and 29 step days. One missing night stays missing.
A measured day with zero steps contributes zero. The baseline compares the
most recent completed day with data to the median of at least seven observed
days in the preceding 28 calendar days within the requested range. Today's
partial values appear in the table only. The difference describes the data
and has no clinical interpretation.

**Data quality** counts every original sample in the trend window. For HR it
shows extra samples in the same second, empty seconds between first and last
readings, and the longest gap. Time off and a slower sampling cadence also
create empty seconds. Unified shows the fallback count and, for distinct
recorders, agreement for the first two inputs. Step views show excluded
overlaps and boundary intervals. Review the source settings before treating
a gap as a dropout.

## Query contract

Call get_timeseries with metric and view set to devices for recorder keys.
Use primary for device and add secondary for compare or unified. Unified
also accepts fallbacks, an ordered array of up to six additional keys. Set
view to preferred to use the desktop's saved device choice for the specified
context (all, workout or daily). Supply start and end explicitly for a
reproducible window. Saved plot ranges do not override MCP query bounds.
Ordinary source queries retain their existing scope. Example arguments follow.

    {"metric":"heart_rate_bpm","view":"preferred","context":"all","start":"-7d"}

- HR picks the last value per UTC second per recorder, then the first
  available recorder in priority order. Counts and agreement metrics are
  computed before reducing the plot. Lag searches ±5 seconds using Pearson
  correlation with at least 30 pairs and 80% of the zero-lag pair count.
  Positive means the secondary trails the primary. Correlation below 0.7
  yields no delay estimate. Smooth signals can make this estimate ambiguous.
- Unified steps admit complete non-overlapping intervals in priority order.
  Never prorate partial overlaps. A missing end reserves the local day.
  Only starts in the requested window are read. Intervals ending beyond it
  are excluded. Partial days can undercount. Conflicting intervals within
  one route are rejected, including overlaps across midnight. An empty selection
  returns a null total. A complete interval with zero steps returns zero.
  Comparisons use local start-day totals.
  The step query limit is 100,000 intervals. Long queries also have a time budget.
- A single-device sleep stage query returns labeled segments with start and
  end times. The truncated flag indicates more segments than the requested
  limit. Stage codes are never averaged.
- list_sessions returns the raw total and maps recording IDs to recorder keys
  in recorder_keys. Devices with the same display name can still be selected
  separately. When groups exist it also returns activity_total and activity_ids.
  get_session returns linked recording IDs and events for
  attached recordings. Legacy untagged sessions can use a source window.
- `get_daily_summary` uses saved device selections by default. Use
  `view="sources"` or an explicit `source_id` to bypass them. A scoped
  context or `view="preferred"` requires a saved selection. Compare returns
  two series. Unified selects the readings before building daily values.
- For device views, `get_timeseries` with `quality=true` includes HR coverage.
  Use `list_sessions` with `review=true` for suggestions and dismissal status.
  The desktop owns all changes to preferences and activity links.
- Schema 6 adds review decisions and `distance_m` to the recorder features
  in schema 5. Keep the versioned backup for use with an older app. Reimport
  an older FIT file to populate available recorder metadata or distance.

## Validation

    python -m pytest tests/test_workout_insights.py tests/test_recorder_pipeline.py tests/test_device_lab.py tests/test_app_live.py tests/test_desktop.py
    python -m ticker.db.schema_snapshot --check

The pipeline test checks backup and restore, the actual loopback MCP endpoint
and the desktop reader against the same saved query. All tests use synthetic
measurements and temporary databases.

See the [validation checklist](validation.md) for the field trials and result log.
