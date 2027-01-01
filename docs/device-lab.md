# Device lab

Run from a checkout with Ticker's normal dependencies installed. Choose a new
directory for each run. The simulator refuses any existing directory and
never opens the regular database. The generated demo has no linked accounts.
Use the desktop launch command with the explicit demo path.

    python -m ticker.simulator ticker-demo
    python -m ticker.app.main --db ticker-demo/demo.sqlite3 --port 0

On Overview select Heart rate and 7 days, then try these views.

| View | Pick | Expected result for the default five minutes |
| --- | --- | --- |
| By device | Chest strap | 290 recorded seconds, with a ten-second gap |
| Unified | Chest strap then Wrist watch | 300 seconds, 10 from fallback |
| Compare | Chest strap and Wrist watch | 290 paired seconds and a mean absolute difference of 4.3 bpm |
| Compare | Wrist watch and Watch export | 300 pairs, zero difference |
| Unified, Steps | Wrist watch then Watch export | 810 steps counted once |

Remember view saves the trend choices per database path and metric in local
settings. Summary cards show latest observations with their original sources.
History suggests finished manual or workout recordings from different routes
when both endpoints are within 30 seconds and the recordings overlap.
Review them before grouping. Group labels are local to desktop History and can
be removed. Grouping leaves the original sessions and MCP counts intact.
The regular trace covers the source window. Raw export includes only HR rows
explicitly tagged with the selected session.

## Test other scenarios

The simulator drives the existing AsyncStore with synthetic observations and
session records. It does not pair radios or connect to any vendor. Pass a
fixed aware timestamp for repeatable tests. Gaps are half-open seconds.
The steps parameter is a total for the entire simulated interval.

    from datetime import datetime, timezone
    from ticker.simulator import VirtualDevice, simulate

    simulate("gap-example", start=datetime(2026, 11, 1, 15, tzinfo=timezone.utc),
             seconds=120, devices=[
                 VirtualDevice("A", gaps=((20, 40),)),
                 VirtualDevice("B", bias=-3, lag=2, gaps=((30, 50),)),
             ])

Run the focused suite with the following command.

    python -m pytest tests/test_device_lab.py tests/test_desktop.py

## Data semantics

Call get_timeseries with metric and view set to devices to list recorder keys.
Use the returned key as primary for device and add secondary for compare or
unified. Supply start and end to bound the query. Existing source queries
are unchanged. Unknown recorder rows stay separate under source:0. The device
identifies the session recorder, which can relay a different sensor. Never
interpret matching traces as proof of independent measurements.

HR chooses the last reading per UTC second per stream. Steps use one stream
per local start day within the requested window. Partial primary coverage can
undercount a day. Intervals are not split across midnight. Conflicting intervals
within a recorder are rejected. Neither mode infers physical identity.
Comparisons use only matched buckets. Totals and differences precede plot
sampling. Device views accept up to 200,000 observations per selected stream.
Choose a shorter range or the ordinary source view for larger histories.
