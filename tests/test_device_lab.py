"""Replay multiple recorders through SQLite, reader and MCP without radio hardware."""
import csv
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone

import pytest

from ticker.app.desktop_data import Reader
from ticker.devices import candidates
from ticker.mcp.tools import ToolError
from ticker.model import iso_utc
from ticker.simulator import VirtualDevice, simulate

START = datetime(2026, 11, 1, 15, tzinfo=timezone.utc)
HR = "heart_rate_bpm"


@pytest.fixture
def demo(tmp_path):
    path = simulate(tmp_path / "fresh", start=START)
    with closing(Reader(path)) as reader:
        yield reader


def call(reader, mode, metric=HR, **extra):
    return reader.tools.call("get_timeseries", {
        "metric": metric, "view": mode, "start": iso_utc(START),
        "end": iso_utc(START + timedelta(minutes=5)), "max_points": 300, **extra})


def keys(reader, metric=HR):
    return [d["key"] for d in call(reader, "devices", metric)["devices"]]


def test_simulator_refuses_existing_directories(tmp_path):
    with pytest.raises(FileExistsError):
        simulate(tmp_path)
    assert not list(tmp_path.iterdir())


def test_gap_fill_retains_provenance_and_raw_rows(demo):
    strap, watch, copy = keys(demo)
    result = call(demo, "unified", primary=strap, secondary=watch)
    assert result["n"] == 300 and result["fallback_count"] == 10
    assert result["selected_counts"] == {strap: 290, watch: 10}
    assert [row[2] for row in result["rows"]][59:71] == [strap] + [watch]*10 + [strap]
    assert call(demo, "device", primary=strap)["n"] == 290
    assert call(demo, "unified", primary=watch, secondary=strap)["fallback_count"] == 0
    assert call(demo, "device", primary=copy)["n"] == 300


def test_comparison_before_sampling(demo):
    strap, watch, copy = keys(demo)
    result = call(demo, "compare", primary=strap, secondary=watch, max_points=10)
    assert len(result["rows"]) == len(result["comparison"]) == 10
    assert result["paired"] == 290 and result["mean_absolute_difference"] > 0
    assert call(demo, "compare", primary=watch, secondary=copy)["mean_absolute_difference"] == 0


def test_step_export_not_counted_twice(demo):
    watch, copy = keys(demo, "steps")
    result = call(demo, "unified", "steps", primary=watch, secondary=copy)
    assert result["total"] == 810 and result["fallback_count"] == 0


def test_unknown_recorder_stays_separate(demo):
    strap, *_ = keys(demo)
    sid = int(strap.split(":")[0])
    with closing(sqlite3.connect(demo.db.path)) as conn:
        conn.execute("UPDATE observations SET session_id=NULL WHERE source_id=? AND ts=?",
                     (sid, iso_utc(START)))
        conn.commit()
    assert call(demo, "device", primary=f"{sid}:0")["n"] == 1
    assert call(demo, "device", primary=strap)["n"] == 289


def test_unpaired_comparison_is_not_zero(tmp_path):
    devices = [VirtualDevice("A", gaps=((0, 150),)), VirtualDevice("B", gaps=((150, 300),))]
    with closing(Reader(simulate(tmp_path / "gap", start=START, devices=devices))) as reader:
        a, b = keys(reader)
        result = call(reader, "compare", primary=a, secondary=b)
        assert result["paired"] == 0 and result["mean_absolute_difference"] is None


def test_reject_ambiguous_requests(demo):
    a, b, _ = keys(demo)
    for args in [dict(primary=a, secondary=a), dict(primary=a),
                 dict(primary=a, secondary=b, source_id=int(a.split(":")[0])),
                 dict(primary=a, secondary="invalid")]:
        with pytest.raises(ToolError):
            call(demo, "unified", **args)


def test_group_candidates_exclude_sleep_and_open_sessions(demo):
    rows = demo.sessions()["rows"]
    assert len(candidates(rows, rows[0][0])) == 2
    rows[1][1] = "sleep"
    rows[2][6] = None
    assert candidates(rows, rows[0][0]) == []


def test_raw_export_is_session_scoped_and_exclusive(demo, tmp_path):
    pytest.importorskip("PySide6.QtCore")
    from ticker.app.desktop_backend import Worker

    worker = Worker(None)
    worker.reader = demo
    path = tmp_path / "trace.csv"
    sid = next(row[0] for row in demo.sessions()["rows"] if row[4] == "Chest strap")
    args = dict(session_id=sid, raw=True, path=path)
    worker.dispatch("export", args)
    with path.open() as f:
        assert len(list(csv.reader(f))) == 291
    with pytest.raises(FileExistsError):
        worker.dispatch("export", args)


def test_two_devices_on_one_source_are_segregated(demo):
    strap, watch, _ = keys(demo)
    sid, did = map(int, strap.split(":"))
    watch_sid, watch_did = map(int, watch.split(":"))
    with closing(sqlite3.connect(demo.db.path)) as conn:
        conn.execute("UPDATE devices SET source_id=? WHERE id=?", (sid, watch_did))
        conn.execute("UPDATE devices SET name='Same name' WHERE source_id=?", (sid,))
        conn.execute("UPDATE sessions SET source_id=?,external_id='watch' WHERE device_id=?",
                     (sid, watch_did))
        conn.execute("UPDATE observations SET source_id=?,external_id='watch' WHERE source_id=?",
                     (sid, watch_sid))
        conn.commit()
    assert call(demo, "device", primary=f"{sid}:{did}")["n"] == 290
    assert call(demo, "device", primary=f"{sid}:{watch_did}")["n"] == 300
    devices = [item for item in call(demo, "devices")["devices"] if item["source_id"] == sid]
    assert len({item["name"] for item in devices}) == 2
    history = demo.tools.call("list_sessions", dict(start=iso_utc(START),
                              end=iso_utc(START+timedelta(minutes=5))))
    keys_by_session = history["recorder_keys"]
    rows = [row for row in history["rows"] if row[4] == "Same name"]
    assert {keys_by_session[str(r[0])] for r in rows} == {strap, f"{sid}:{watch_did}"}
    assert candidates(rows, rows[0][0], keys_by_session) == [rows[1]]
    with pytest.raises(ToolError, match="Unknown recorder"):
        call(demo, "device", primary=watch)


def test_refuse_overlapping_step_intervals(demo):
    watch, copy = keys(demo, "steps")
    with closing(sqlite3.connect(demo.db.path)) as conn:
        conn.execute("""INSERT INTO observations
            (source_id,metric_id,ts,end_ts,value,external_id,session_id,ingested_at)
            SELECT source_id,metric_id,ts,end_ts,value,'other',session_id,ingested_at
            FROM observations WHERE source_id=? AND metric_id=(SELECT id FROM metrics WHERE name='steps')""",
                     (int(watch.split(":")[0]),))
        conn.commit()
    with pytest.raises(ToolError, match="Overlapping"):
        call(demo, "unified", "steps", primary=watch, secondary=copy)
