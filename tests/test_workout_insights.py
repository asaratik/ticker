"""End-to-end regressions for the offline and paired workflows in docs/validation.md."""

import json
import sqlite3
import time
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import pytest

from ticker.app.desktop_data import Reader
from ticker.app.live import LiveError
from ticker.app.live_group import LiveGroup
from ticker.app.settings import Settings
from ticker.db import migrate, store
from ticker.devices import matches
from ticker.ingest.session_logger import SessionLogger
from ticker.insights import baseline
from ticker.mcp.tools import ToolError
from ticker.model import Observation, iso_utc
from ticker.simulator import DEFAULT, VirtualSensor, dual, replay, simulate

UTC = timezone.utc
# The five-minute run crosses the autumn time change in Seattle.
START = datetime(2026, 11, 1, 8, 59, tzinfo=UTC)
END = START + timedelta(minutes=5)
HR = "heart_rate_bpm"


def series(reader, mode, metric=HR, **kwargs):
    return reader.tools.call("get_timeseries", dict(
        metric=metric, view=mode, start=iso_utc(START), end=iso_utc(END), **kwargs))


def remember(writer, metric, mode, first, second, **kwargs):
    writer.device_change("preference", selection=dict(
        metric=metric, view=mode, primary=first, secondary=second, **kwargs)).result(10)


def test_dual_replay_preserves_two_clocks_one_activity_and_one_daily_value(tmp_path):
    path = dual(tmp_path / "pair", start=START)
    with closing(Reader(path)) as reader:
        reader.tools.zone = ZoneInfo("America/Los_Angeles")
        reader.tools.now = lambda: END + timedelta(days=1)
        recordings = reader.sessions(review=True)
        assert (recordings["total"], recordings["activity_total"]) == (2, 1)
        assert recordings["suggestions"] == {}
        sessions = {row[4]: reader.session(row[0]) for row in recordings["rows"]}
        for session in sessions.values():
            assert session["session"]["duration_min"] == 5
            assert [(e["kind"], e["elapsed_s"]) for e in session["events"]] == [("lap", 75)]
            assert len(session["related_recordings"]) == 2
        strap = {m["metric"]: m["n"] for m in sessions["Virtual strap"]["metrics"]}
        assert strap[HR] == strap["rr_interval_ms"] == 290
        assert strap["hrv_rmssd_ms"] > 0
        assert [m["metric"] for m in sessions["Virtual watch"]["metrics"]] == [HR]
        saved = series(reader, "devices")["preferred"]
        a, b = saved["primary"], saved["secondary"]
        plot = series(reader, "preferred", max_points=10, quality=True)
        assert plot["sampled"] and len(plot["rows"]) == 10
        assert plot["coverage"][a] == dict(samples=290, occupied_seconds=290, same_second_extra=0,
                                          span_seconds=300, empty_seconds=10, gaps=1, longest_gap_s=10)
        assert plot["coverage"][b]["empty_seconds"] == 0
        assert plot["selected_counts"] == {a: 290, b: 10}
        report = reader.quality(HR, None, 7, view="unified", context="all", primary=a, secondary=b)
        assert report["paired"] == 290 and report["estimated_lag_s"] == 2
        assert report["unmatched"] == [0, 10]
        day, = reader.daily(HR)["series"]
        assert day["selected_counts"] == plot["selected_counts"]
        assert day["rows"] == [["2026-11-01", round(plot["mean"], 1), 95, 154, 300]]
        assert day["fallback_count"] == 10
        raw = reader.tools.call("get_daily_summary", {"metrics": [HR], "view": "sources"})
        assert raw["results"][0]["series"][0]["rows"][0][-1] == 590
        with pytest.raises(ToolError, match="No saved selection"):
            reader.daily(HR, "daily")


def test_same_second_samples_use_identical_selection_in_daily_and_compare(tmp_path):
    path = simulate(tmp_path / "extra", start=START)
    with closing(Reader(path)) as reader, closing(store.AsyncStore(path)) as writer:
        reader.tools.now = lambda: END
        reader.tools.zone = UTC
        a, b, _ = series(reader, "devices")["devices"]
        writer.insert_observations(a["source_id"], [Observation(
            HR, START + timedelta(milliseconds=500), 180, recorder_id=a["device_id"])])
        assert writer.flush()
        remember(writer, HR, "compare", a["key"], b["key"])
        plot = series(reader, "preferred", quality=True)
        assert plot["coverage"][a["key"]]["same_second_extra"] == 1
        assert plot["selected_counts"] == {a["key"]: 290, b["key"]: 300}
        first, second = reader.daily(HR)["series"]
        assert first["rows"][0][-2:] == [180, 290]
        assert second["rows"][0][-1] == 300
        assert second["selected_counts"] == {b["key"]: 300}
        for item in (a, b):
            writer.device_change("alias", device_id=item["device_id"], name="Same watch").result(5)
        with pytest.raises(ToolError, match="Same physical recorder"):
            reader.daily(HR)


def test_daily_steps_whole_intervals_context_and_partial_day(tmp_path):
    path = simulate(tmp_path / "steps", start=START)
    with closing(Reader(path)) as reader, closing(store.AsyncStore(path)) as writer:
        reader.tools.zone = UTC
        reader.tools.now = lambda: END
        a, b = (r["key"] for r in series(reader, "devices", "steps")["devices"])
        remember(writer, "steps", "unified", a, b, context="workout")
        result, = reader.daily("steps", "workout")["series"]
        assert result["rows"] == [["2026-11-01", 810, 1]]
        assert result["excluded_overlaps"] == 1
        assert len(reader.daily("steps")["series"]) == 2
        reader.tools.now = lambda: END - timedelta(seconds=1)
        result, = reader.daily("steps", "workout")["series"]
        assert result["rows"] == [] and result["excluded_boundary_intervals"] == 2
        assert "latest" not in result["summary"]


def test_baseline_skips_missing_dates_today_and_old_values_but_keeps_zero():
    today = date(2026, 11, 30)
    values = {(today - timedelta(days=d)).isoformat(): (1, n, n, n, n) for d, n in
              [(0, 200), (1, 0), (2, 10), (3, 14), (4, 9), (6, 8), (10, 10), (15, 12), (29, 11), (30, 80)]}
    assert baseline(values, True, today) == dict(day="2026-11-29", value=0, days=7,
                                                minimum_days=7, median=10, delta=-10,
                                                median_absolute_deviation=1)
    del values["2026-11-01"]
    assert "median" not in baseline(values, False, today)
    assert baseline({}, False, today) == {"days": 0, "minimum_days": 7}


def test_fit_distance_and_on_demand_route_are_recording_specific(tmp_path):
    path = replay(tmp_path / "replay", start=START)
    fit = path.with_name("virtual.fit")
    with closing(Reader(path)) as reader:
        reader.tools.now = lambda: END + timedelta(hours=1)
        ids = {row[1]: row[0] for row in reader.sessions()["rows"]}
        metrics = {m["metric"]: m for m in reader.session(ids["workout"])["metrics"]}
        assert set(metrics) == {HR, "distance_m"}
        assert (metrics["distance_m"]["n"], metrics["distance_m"]["total"]) == (1, 870)
        assert len(reader.route(ids["workout"], fit)) == 300
        with pytest.raises(ValueError, match="created this recording"):
            reader.route(ids["manual"], fit)
        second = replay(tmp_path / "other", start=START - timedelta(days=1))
        with pytest.raises(ValueError, match="created this recording"):
            reader.route(ids["workout"], second.with_name("virtual.fit"))
        fit.unlink()
        with pytest.raises(ValueError, match="original"):
            reader.route(ids["workout"], fit)
        assert reader.session(ids["workout"])["fit"]


def test_review_dismiss_restore_and_add_to_an_existing_group(tmp_path):
    path = simulate(tmp_path / "review", start=START)
    with closing(Reader(path)) as reader, closing(store.AsyncStore(path)) as writer:
        reader.tools.now = lambda: END
        first, second, third = [row[0] for row in reader.sessions()["rows"]]
        choices = reader.tools.call("list_sessions", {"review": True, "limit": 1})
        assert len(choices["suggestions"][str(first)]) == 2  # Includes off-page matches.
        writer.device_change("separate", members=[second, first]).result(5)
    with closing(Reader(path)) as reader, closing(store.AsyncStore(path)) as writer:
        reader.tools.now = lambda: END
        choices = reader.sessions(review=True)["suggestions"]
        for a, b in ((first, second), (second, first)):
            assert [m["id"] for m in choices[str(a)] if m["dismissed"]] == [b]
        writer.device_change("reconsider", members=[first, second]).result(5)
        assert not any(m["dismissed"] for m in reader.sessions(review=True)["suggestions"][str(first)])
        writer.device_change("group", members=[first, second]).result(5)
        candidate, = reader.sessions(review=True)["suggestions"][str(third)]
        assert candidate["id"] == first and candidate["existing_activity"]
        writer.device_change("group", members=[first, third]).result(5)
        assert reader.sessions(review=True)["suggestions"] == {}
        assert reader.sessions()["activity_total"] == 1
        writer.device_change("ungroup", leader=first).result(5)
        assert reader.sessions()["total"] == 3
        assert all(reader.session(s)["session"]["readings_attached"] for s in (first, second, third))


def test_match_requires_both_overlap_and_close_endpoints():
    assert matches(START, END, START + timedelta(seconds=30), END)
    assert not matches(START, END, START + timedelta(seconds=31), END)
    later = END + timedelta(hours=1)
    assert not matches(START, later, START + timedelta(seconds=121), later)
    assert not matches(START, START, START, START)


def test_v5_upgrade_preserves_saved_rules_and_original_backup(tmp_path):
    path = tmp_path / "v5.sqlite3"
    choice = json.dumps(dict(metric=HR, context="all", source_id=1))
    with closing(migrate.open_db(path)) as conn:
        for args in migrate.available()[:5]:
            migrate._apply_one(conn, *args)
        store.ensure_source(conn, "stream", "ble", "Strap")
        conn.execute("INSERT INTO device_preferences VALUES (?,?,?)", (HR, "all", choice))
    assert migrate.migrate(path) == [6]
    assert migrate.migrate(path) == []
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT selection FROM device_preferences").fetchone() == (choice,)
        assert conn.execute("SELECT * FROM separate_recordings").fetchall() == []
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        assert "distance_m" in store.metric_ids(conn)
    with closing(sqlite3.connect(migrate.backup_path(path, 5))) as old:
        assert migrate.current_version(old) == 5 and "distance_m" not in store.metric_ids(old)


def test_forerunner_970_is_a_declared_bridge_target():
    manifest = Path(__file__).resolve().parents[1] / "connectiq/TickerBridge/manifest.xml"
    for resource in (manifest.parent / "resources").rglob("*.xml"):
        ElementTree.parse(resource)
    products = ElementTree.parse(manifest).findall(".//{http://www.garmin.com/xml/connectiq}product")
    assert [product.get("id") for product in products].count("fr970") == 1


def wait_connected(group):
    deadline = time.monotonic() + 5
    while group.snapshot()["status"] != "connected":
        if time.monotonic() >= deadline:
            pytest.fail("Virtual recorders did not connect")
        time.sleep(.01)


def test_paired_controls_require_both_sources_and_never_save_paused_data(tmp_path, monkeypatch):
    path = tmp_path / "live.sqlite3"
    store.connect(path).close()
    monkeypatch.setenv("HRM_SOURCE", "both")
    sensors, clock = {}, [START]

    def source(kind, out, address):
        device = VirtualSensor(kind, out, "TEST-" + kind)
        # Make the watch connect later than the strap.
        if kind == "http":
            device.start = lambda: None
        sensors[kind] = device
        return device

    with closing(store.AsyncStore(path)) as writer, closing(LiveGroup(
            Settings.beside(path), writer, db_path=path, make_source=source,
            make_logger=lambda kind, out: SessionLogger(kind, path, out, store=writer, clock=lambda: clock[0]),
            clock=lambda: clock[0].timestamp())) as group:
        group.start()
        assert group.snapshot()["status"] == "partial"
        with pytest.raises(LiveError, match="Connect both"):
            group.start_session()
        with pytest.raises(LiveError, match="HRM_SOURCE"):
            group.set_source("ble")
        VirtualSensor.start(sensors["http"])
        wait_connected(group)
        group.start_session("Together")
        for sensor in sensors.values():
            sensor.sample(clock[0], 100)
        clock[0] += timedelta(seconds=5)
        group.mark("pause")
        for sensor in sensors.values():
            sensor.sample(clock[0], 200)
        clock[0] += timedelta(seconds=15)
        group.mark("resume")
        for sensor in sensors.values():
            sensor.sample(clock[0], 110)
        clock[0] += timedelta(seconds=5)
        state = group.mark("lap")
        for channel in state["channels"].values():
            assert channel["session"]["n"] == 2
            assert channel["session"]["elapsed_s"] == 10
        group.stop_session()
    with closing(Reader(path)) as reader:
        reader.tools.now = lambda: END
        rows = reader.sessions()["rows"]
        assert len(rows) == 2
        for row in rows:
            detail = reader.session(row[0])
            assert [r[1] for r in detail["heart_rate"]["rows"]] == [100, 110]
            assert [event["kind"] for event in detail["events"]] == ["pause", "resume", "lap"]


def test_dismissal_applies_to_the_entire_activity_until_reconsidered(tmp_path):
    path = simulate(tmp_path / "separate", start=START)
    with closing(Reader(path)) as reader, closing(store.AsyncStore(path)) as writer:
        reader.tools.now = lambda: END
        a, b, c = [row[0] for row in reader.sessions()["rows"]]
        writer.device_change("separate", members=[a, c]).result(5)
        writer.device_change("group", members=[b, a]).result(5)
        choice, = reader.sessions(review=True)["suggestions"][str(c)]
        assert choice["id"] == b and choice["dismissed"]
        with pytest.raises(ValueError, match="kept separate"):
            writer.device_change("group", members=[b, c]).result(5)
        assert reader.sessions()["activity_total"] == 2
        writer.device_change("reconsider", members=[c, b]).result(5)
        assert not reader.sessions(review=True)["suggestions"][str(c)][0]["dismissed"]
        writer.device_change("group", members=[b, c]).result(5)
        assert reader.sessions()["activity_total"] == 1


def test_an_existing_activity_cannot_admit_the_same_recorder_twice(tmp_path):
    path = simulate(tmp_path / "duplicate", start=START, devices=DEFAULT[:2])
    with closing(store.connect(path)) as conn:
        a, b = [r[0] for r in conn.execute("SELECT id FROM sessions ORDER BY id")]
        c = conn.execute(
            "INSERT INTO sessions(source_id,device_id,start_ts,end_ts,kind) "
            "SELECT source_id,device_id,start_ts,end_ts,kind FROM sessions WHERE id=?", (b,)
        ).lastrowid
    with closing(Reader(path)) as reader, closing(store.AsyncStore(path)) as writer:
        reader.tools.now = lambda: END
        writer.device_change("group", members=[a, b]).result(5)
        assert reader.sessions(review=True)["suggestions"] == {}
        with pytest.raises(ValueError, match="already includes"):
            writer.device_change("group", members=[a, c]).result(5)
        assert reader.sessions()["activity_total"] == 2
