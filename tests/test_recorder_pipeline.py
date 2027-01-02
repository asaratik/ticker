"""Reproducible cross-layer checks for the device backend."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from urllib.request import Request, urlopen

import pytest

import fitbuild
from ticker.app.desktop_data import Reader
from ticker.app.runtime import Runtime
from ticker.db import backup, migrate, store
from ticker.device_settings import recover
from ticker.ingest import importer
from ticker.mcp.tools import ToolError
from ticker.model import Observation, SessionRecord, iso_utc
from ticker.simulator import replay, simulate

START = datetime(2026, 11, 1, 15, tzinfo=timezone.utc)
HR = "heart_rate_bpm"


def query(reader, view, metric=HR, **opts):
    return reader.tools.call("get_timeseries", dict(
        metric=metric, view=view, start=iso_utc(START),
        end=iso_utc(START + timedelta(minutes=5)), **opts))


def test_replay_and_real_mcp_roundtrip(tmp_path, monkeypatch):
    monkeypatch.delenv("HRM_SOURCE", raising=False)
    monkeypatch.delenv("TICKER_API_TOKEN", raising=False)
    path = replay(tmp_path / "lab", start=START)
    restored = tmp_path / "restored.sqlite3"
    backup.restore(backup.create(path, tmp_path / "snapshot.sqlite3"), restored)
    runtime = Runtime(restored, host="127.0.0.1", port=0, builders={})
    runtime.start()
    try:
        args = dict(metric=HR, view="preferred", start=iso_utc(START),
                    end=iso_utc(START + timedelta(minutes=5)), max_points=20)
        message = dict(jsonrpc="2.0", id=1, method="tools/call",
                       params=dict(name="get_timeseries", arguments=args))
        request = Request(runtime.url + "/mcp", data=json.dumps(message).encode(),
                          headers={"Content-Type": "application/json", "Accept": "application/json"})
        with urlopen(request, timeout=10) as response:
            result = json.load(response)["result"]
        assert not result["isError"], result
        payload = json.loads(result["content"][0]["text"])
        assert payload["n"] == 300 and payload["fallback_count"] == 10
        assert len(payload["rows"]) == 20
        with closing(Reader(restored)) as reader:
            sessions = reader.sessions()
            assert (sessions["total"], sessions["activity_total"]) == (2, 1)
            saved = query(reader, "devices")["preferred"]
            paired = query(reader, "compare", primary=saved["primary"], secondary=saved["secondary"])
            assert paired["estimated_lag_s"] == 2
            assert paired["unmatched"] == [0, 10] and paired["correlation"] > .99
            assert payload == query(reader, "preferred", max_points=20)
            leader = next(iter(sessions["activity_ids"].values()))
            runtime.writer.device_change("ungroup", leader=leader).result(5)
            assert "activity_ids" not in reader.sessions()
            assert reader.sessions()["total"] == 2
    finally:
        runtime.stop()


def test_fit_sessions_and_monitoring_from_two_recorders(tmp_path):
    path = tmp_path / "fit.sqlite3"
    file = tmp_path / "source.fit"
    with closing(store.connect(path)) as conn, closing(store.AsyncStore(path)) as writer:
        for serial, value in ((100, 100), (200, 150), (100, 100)):
            file.write_bytes(fitbuild.activity(START, serial=serial, heart_rates=[value]*60))
            importer.run_import(conn, writer, "garmin", file)
            file.write_bytes(fitbuild.monitoring(START+timedelta(minutes=2),
                                                heart_rates=[value-20]*3, serial=serial))
            importer.run_import(conn, writer, "garmin", file)
        assert conn.execute("SELECT count(*) FROM devices").fetchone()[0] == 2
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    with closing(Reader(path)) as reader:
        keys = [r["key"] for r in query(reader, "devices")["devices"]]
        assert len(keys) == 2
        for key, value in zip(keys, (100, 150)):
            workout = query(reader, "device", context="workout", primary=key)
            assert workout["n"] == 60 and workout["mean"] == value
            daily = query(reader, "device", context="daily", primary=key)
            assert daily["mean"] == value-20 and daily["n"] == 3
        assert sorted({r[1] for session in reader.sessions()["rows"]
                       for r in reader.session(session[0])["heart_rate"]["rows"]}) == [100, 150]
        assert all(len(reader.session(row[0])["heart_rate"]["rows"]) == 60
                   for row in reader.sessions()["rows"])


def test_db_scoped_aliases_and_context_preferences(tmp_path):
    path = simulate(tmp_path / "demo", start=START)
    with closing(Reader(path)) as reader, closing(store.AsyncStore(path)) as writer:
        a, b, c = query(reader, "devices")["devices"]
        spec = dict(metric=HR, context="workout", view="unified",
                    primary=a["key"], secondary=b["key"], fallbacks=[c["key"]])
        writer.device_change("preference", selection=spec).result(5)
        assert query(reader, "preferred", context="workout")["n"] == 300
        with pytest.raises(ToolError, match="No saved"):
            query(reader, "preferred", context="daily")
        for item in (b, c):
            writer.device_change("alias", device_id=item["device_id"], name="My watch").result(5)
        assert query(reader, "preferred", context="workout")["shared_recorder"]
        with pytest.raises(ToolError, match="Same physical"):
            query(reader, "compare", primary=b["key"], secondary=c["key"])
        writer.device_change("alias", device_id=c["device_id"], name="").result(5)
        assert query(reader, "compare", primary=b["key"], secondary=c["key"])["paired"] == 300


def test_complete_step_intervals_in_priority_order(tmp_path):
    path = tmp_path / "steps.sqlite3"
    with closing(store.connect(path)) as conn, closing(store.AsyncStore(path)) as writer:
        keys = []
        for name, intervals in (("Watch", [(1, 2, 10), (3, 4, 30)]),
                                ("Phone", [(0, 1, 5), (1, 3, 99), (3, 4, 30), (4, 6, 200)]),
                                ("Other", [(2, 3, 7)])):
            sid = store.ensure_source(conn, "import", "sim", name)
            keys.append(f"{sid}:0")
            writer.insert_observations(sid, [Observation("steps", START+timedelta(minutes=a), n,
                                                         START+timedelta(minutes=b))
                                             for a, b, n in intervals])
        assert writer.flush()
    with closing(Reader(path)) as reader:
        out = query(reader, "unified", "steps", primary=keys[0], secondary=keys[1], fallbacks=keys[2:])
        assert out["total"] == 52 and out["fallback_count"] == 2
        assert out["excluded_overlaps"] == 2 and out["excluded_boundary_intervals"] == 1
        assert [r[1] for r in out["rows"]] == [5, 10, 7, 30]


def test_no_complete_intervals_is_distinct_from_zero_steps(tmp_path):
    path = tmp_path / "partial.sqlite3"
    with closing(store.connect(path)) as conn, closing(store.AsyncStore(path)) as writer:
        a = store.ensure_source(conn, "import", "sim", "Watch")
        b = store.ensure_source(conn, "import", "sim", "Phone")
        writer.insert_observations(a, [Observation("steps", START, 0, START+timedelta(minutes=10))])
        assert writer.flush()
    with closing(Reader(path)) as reader:
        choice = dict(primary=f"{a}:0", secondary=f"{b}:0")
        partial = query(reader, "unified", "steps", **choice)
        assert partial["excluded_boundary_intervals"] == 1
        assert partial["total"] is None and partial["n"] == 0
        complete = reader.tools.call("get_timeseries", dict(
            metric="steps", view="unified", start=iso_utc(START),
            end=iso_utc(START+timedelta(minutes=10)), **choice))
        assert complete["total"] == 0 and complete["n"] == 1


@pytest.mark.parametrize("view", ["compare", "unified"])
def test_open_step_total_cannot_overlap_a_previous_night(view, tmp_path):
    path = tmp_path / "midnight.sqlite3"
    # The daily total reserves all of the second day, including 00:00–00:01.
    midnight = START.replace(hour=0) + timedelta(days=1)
    with closing(store.connect(path)) as conn, closing(store.AsyncStore(path)) as writer:
        a = store.ensure_source(conn, "import", "sim", "Watch")
        b = store.ensure_source(conn, "import", "sim", "Phone")
        writer.insert_observations(a, [
            Observation("steps", midnight-timedelta(minutes=1), 100, midnight+timedelta(minutes=1)),
            Observation("steps", midnight+timedelta(minutes=2), 500)])
        assert writer.flush()
    with closing(Reader(path)) as reader:
        reader.tools.zone = timezone.utc
        with pytest.raises(ToolError, match="Overlapping"):
            reader.tools.call("get_timeseries", dict(
                metric="steps", view=view, primary=f"{a}:0", secondary=f"{b}:0",
                start=iso_utc(START), end=iso_utc(midnight+timedelta(days=1))))


def test_sleep_stages_by_recorder_keep_intervals_and_labels(tmp_path):
    path = tmp_path / "stages.sqlite3"
    with closing(store.connect(path)) as conn, closing(store.AsyncStore(path)) as writer:
        a = store.ensure_source(conn, "import", "sim", "Watch")
        b = store.ensure_source(conn, "import", "sim", "Ring")
        for sid, stage in ((a, "deep"), (b, "light")):
            writer.insert_observations(sid, [
                Observation("sleep_stage", START + timedelta(seconds=i), 1,
                            START + timedelta(seconds=i+1), text_value=stage) for i in range(12)])
        assert writer.flush()
    with closing(Reader(path)) as reader:
        out = query(reader, "device", "sleep_stage", primary=f"{a}:0", max_points=10)
        assert out["columns"] == ["start", "end", "value", "stream"]
        assert out["n"] == 12 and len(out["rows"]) == 10 and out["truncated"]
        assert out["rows"][0] == [iso_utc(START), iso_utc(START+timedelta(seconds=1)), "deep", f"{a}:0"]
        assert "mean" not in out and "maximum" not in out


def test_recovery_only_closes_unfinished_manual_streams(tmp_path):
    path = tmp_path / "unfinished.sqlite3"
    with closing(store.connect(path)) as conn, closing(store.AsyncStore(path)) as writer:
        sid = store.ensure_source(conn, "stream", "sim", "Strap")
        writer.begin_session(sid, SessionRecord("run", START))
        writer.insert_observations(sid, [Observation(HR, START+timedelta(seconds=4), 88, session_key="run")])
        writer.begin_session(sid, SessionRecord("sleep", START, kind="sleep"))
        assert writer.flush()
    with closing(store.connect(path)) as conn:
        assert recover(conn) == 1 and recover(conn) == 0
        assert conn.execute("SELECT kind FROM sessions WHERE end_ts IS NULL").fetchall() == [("sleep",)]
        assert conn.execute("SELECT kind,elapsed_s FROM session_events").fetchall() == [("recovered", 4)]
        assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 1


def test_upgrade_preserves_legacy_rows_and_makes_backup(tmp_path):
    path = tmp_path / "old.sqlite3"
    with closing(migrate.open_db(path)) as conn:
        for args in migrate.available()[:4]:
            migrate._apply_one(conn, *args)
        sid = store.ensure_source(conn, "pull", "vendor", "Test")
        conn.execute("INSERT INTO observations(source_id,metric_id,ts,value,ingested_at) "
                     "VALUES (?,?,?,?,?)", (sid, store.metric_ids(conn)[HR], iso_utc(START), 71, iso_utc(START)))
    assert migrate.migrate(path) == [5, 6]
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT value,recorder_id FROM observations").fetchall() == [(71, None)]
    with closing(sqlite3.connect(migrate.backup_path(path, 4))) as old:
        assert migrate.current_version(old) == 4
        assert old.execute("SELECT value FROM observations").fetchone() == (71,)
