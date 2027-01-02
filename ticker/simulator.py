"""Generate a repeatable, isolated desktop demo via the production writer."""

import argparse
import math
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from ticker.db import store
from ticker.model import Observation, SessionRecord, now_utc


@dataclass(frozen=True)
class VirtualDevice:
    name: str
    bias: int = 0
    lag: int = 0
    gaps: tuple = ()
    steps: int = 0
    route: str = "stream"

    def readings(self, start, seconds):
        for i in range(seconds):
            if any(a <= i < b for a, b in self.gaps):
                continue
            t = max(0, i - self.lag)
            bpm = round(95 + min(50, t / 2) + 9 * math.sin(t / 12))
            yield Observation("heart_rate_bpm", start + timedelta(seconds=i),
                              bpm + self.bias, session_key="run")
        if self.steps:
            yield Observation("steps", start, self.steps, start + timedelta(seconds=seconds),
                              session_key="run")


DEFAULT = (
    VirtualDevice("Chest strap", gaps=((60, 70),)),
    VirtualDevice("Wrist watch", bias=-4, lag=2, steps=810),
    VirtualDevice("Watch export", bias=-4, lag=2, steps=810, route="import"),
)


def simulate(directory, *, start=None, seconds=300, devices=DEFAULT):
    if not 1 <= seconds <= 86400:
        raise ValueError("Choose 1–86400 seconds")
    start = start or now_utc().replace(microsecond=0) - timedelta(seconds=seconds + 1)
    end = start + timedelta(seconds=seconds)
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    path = directory / "demo.sqlite3"
    streams = []
    with closing(store.connect(path)) as conn:
        for index, device in enumerate(devices):
            sid = store.ensure_source(conn, device.route, "simulator", f"Demo {index + 1}")
            did = store.ensure_device(conn, sid, f"virtual-{index}", device.name)
            streams.append((sid, did, device))
    writer = store.AsyncStore(path)
    try:
        for sid, did, device in streams:
            writer.begin_session(sid, SessionRecord("run", start, end, "workout",
                                                    "Simulated run", "demo-run"), did)
            writer.insert_observations(sid, list(device.readings(start, seconds)))
        if not writer.flush(timeout=60) or writer.rejected or writer.dropped:
            raise RuntimeError(writer.fault or "Simulation write failed")
    finally:
        if not writer.close():
            raise RuntimeError("Simulation writer did not drain")
    return path


class VirtualSensor:
    """A controllable HRSource-compatible queue producer. No radio or timer."""

    def __init__(self, kind, out_queue, address=None):
        self.queue = out_queue
        self.address = address or "SIM-STRAP"
        self.name = "Virtual strap"

    def start(self):
        self.queue.put(dict(type="status", status="connected", device_name=self.name,
                            device_address=self.address))

    def stop(self):
        self.queue.put(dict(type="status", status="disconnected"))

    def sample(self, instant, bpm, rr=()):
        from ticker.model import iso_utc
        self.queue.put(dict(type="sample", timestamp=iso_utc(instant), hr=bpm,
                            rr_intervals_ms=list(rr)))


def _activity(start, seconds, readings):
    """Synthetic FIT route and watch readings with a file checksum."""
    import struct
    from ticker.sources.fit import FIT_EPOCH

    epoch = int((start - FIT_EPOCH).total_seconds())
    body = bytearray()

    def define(local, number, fields):
        body.extend(struct.pack("<BBBH B", 64 + local, 0, 0, number, len(fields)))
        for field in fields:
            body.extend(bytes(field))

    define(0, 0, [(0, 1, 0), (3, 4, 0x8c), (4, 4, 0x86)])
    body.extend(struct.pack("<BBII", 0, 4, 970001, epoch))
    define(1, 20, [(253, 4, 0x86), (3, 1, 2), (0, 4, 0x85), (1, 4, 0x85)])
    for i, bpm in enumerate(readings):
        angle = 2 * math.pi * i / seconds
        scale = 2**31 / 180
        lat = round((.00115 * seconds/300 * math.sin(angle)) * scale)
        lon = round((.00135 * seconds/300 * math.cos(angle)) * scale)
        body.extend(struct.pack("<BIBii", 1, epoch + i, bpm, lat, lon))
    define(2, 18, [(253, 4, 0x86), (2, 4, 0x86), (5, 1, 0), (7, 4, 0x86), (9, 4, 0x86)])
    body.extend(struct.pack("<BIIBII", 2, epoch + seconds, epoch, 1, seconds * 1000, seconds * 290))
    payload = struct.pack("<BBHI4s", 12, 32, 2132, len(body), b".FIT") + body
    crc = 0
    for byte in payload:
        crc ^= byte
        for _ in range(8):
            crc = (crc >> 1) ^ (0xa001 if crc & 1 else 0)
    return payload + struct.pack("<H", crc)


def replay(directory, *, start=None, seconds=300):
    """Drive live queue, real FIT importer twice, and Garmin day-response parser."""
    from types import SimpleNamespace
    from ticker.app.live import LiveMonitor
    from ticker.ingest import importer
    from ticker.ingest.normalizer import Normalizer
    from ticker.ingest.session_logger import SessionLogger
    from ticker.sources.garmin import PARSERS
    from ticker.app.desktop_data import Reader
    from ticker.model import iso_utc

    if not 90 <= seconds <= 3600:
        raise ValueError("Replay needs 90–3600 seconds")
    start = (start or now_utc() - timedelta(seconds=seconds + 1)).replace(microsecond=0)
    end = start + timedelta(seconds=seconds)
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    path = directory / "demo.sqlite3"
    with closing(store.connect(path)) as conn:
        cloud = store.ensure_source(conn, "import", "simulator", "Mock Connect")
    writer = store.AsyncStore(path)
    clock = [start]
    sensors = []

    def make(*args):
        sensor = VirtualSensor(*args)
        sensors.append(sensor)
        return sensor

    settings = SimpleNamespace(live_source="ble", live_source_pinned=False, ble_address=None)
    monitor = LiveMonitor(settings, writer, db_path=path, make_source=make,
                          make_logger=lambda kind, q: SessionLogger(
                              kind, path, q, store=writer, clock=lambda: clock[0]),
                          clock=lambda: clock[0].timestamp())
    try:
        monitor.start()
        try:
            monitor.start_session("Replay run")
            sensor = sensors[0]
            for row in DEFAULT[0].readings(start, seconds):
                if row.ts == start + timedelta(seconds=70):
                    sensor.stop()
                    sensor.start()
                sensor.sample(row.ts, row.value)
            clock[0] = end
            monitor.stop_session()
        finally:
            monitor.close()

        watch = [r for r in DEFAULT[1].readings(start, seconds) if r.metric == "heart_rate_bpm"]
        fit = directory / "virtual.fit"
        fit.write_bytes(_activity(start, seconds, [r.value for r in watch]))
        with closing(store.connect(path, migrate_first=False)) as conn:
            for _ in range(2):
                importer.run_import(conn, writer, "garmin", fit)
        payload = {"heartRateValues": [[int(r.ts.timestamp()*1000), r.value] for r in watch]}
        normalizer = Normalizer(writer, cloud)
        normalizer.feed(PARSERS["heart_rate_bpm"](payload, start.date()))
        normalizer.flush()
        if not writer.flush() or writer.rejected or writer.dropped:
            raise RuntimeError("Replay lost observations")
        with closing(Reader(path)) as reader:
            options = reader.tools.call("get_timeseries", dict(metric="heart_rate_bpm", view="devices"))
            keys = {d["source_id"]: d["key"] for d in options["devices"]}
            sessions = reader.sessions()["rows"]
            if len(sessions) != 2:
                raise RuntimeError("Expected one live session and one FIT session")
            workout = next(row[0] for row in sessions if row[1] == "workout")
            distances = [m for m in reader.session(workout)["metrics"] if m["metric"] == "distance_m"]
            if (len(distances) != 1 or distances[0]["n"] != 1 or
                    distances[0]["total"] != round(seconds * 2.9, 2)):
                raise RuntimeError("FIT workout distance missing or duplicated")
            with reader.db.session() as conn:
                sources = dict(conn.execute("SELECT kind,source_id FROM sessions"))
            spec = dict(metric="heart_rate_bpm", view="unified", context="all",
                        primary=keys[sources["manual"]], secondary=keys[sources["workout"]],
                        fallbacks=[keys[cloud]], days=7, source_id=None)
            writer.device_change("preference", selection=spec).result(10)
            writer.device_change("group", members=[row[0] for row in sessions]).result(10)
    finally:
        if not writer.close():
            raise RuntimeError("Replay failed to drain")
    with closing(Reader(path)) as reader:
        args = dict(metric="heart_rate_bpm", view="preferred", start=iso_utc(start), end=iso_utc(end))
        result = reader.tools.call("get_timeseries", args)
        if (result["n"] != seconds or result["fallback_count"] != 10 or
                sorted(result["counts"].values()) != [seconds-10, seconds, seconds] or
                reader.sessions().get("activity_total") != 1):
            raise RuntimeError("Replay verification failed")
    return path


def dual(directory, *, start=None, seconds=300):
    """Feed two virtual transports through the real live coordinator and verify storage."""
    import time
    from types import SimpleNamespace
    from ticker.app.live_group import LiveGroup
    from ticker.app.desktop_data import Reader
    from ticker.ingest.session_logger import SessionLogger
    from ticker.model import iso_utc

    if not 90 <= seconds <= 3600:
        raise ValueError("Dual replay needs 90–3600 seconds")
    start = (start or now_utc() - timedelta(seconds=seconds+1)).replace(microsecond=0)
    path = Path(directory) / "demo.sqlite3"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=False)
    store.connect(path).close()
    clock = [start]
    sensors = {}

    def make(kind, out, _):
        sensor = VirtualSensor(kind, out, "SIM-" + kind.upper())
        sensor.name = "Virtual strap" if kind == "ble" else "Virtual watch"
        sensors[kind] = sensor
        return sensor

    settings = SimpleNamespace(live_source="both", live_source_pinned=False, ble_address=None)
    with closing(store.AsyncStore(path)) as writer:
        with closing(LiveGroup(settings, writer, db_path=path, make_source=make,
                               make_logger=lambda kind, out: SessionLogger(
                                   kind, path, out, store=writer, clock=lambda: clock[0]),
                               clock=lambda: clock[0].timestamp())) as group:
            group.start()
            deadline = time.monotonic() + 5
            while group.snapshot()["status"] != "connected":
                if time.monotonic() >= deadline:
                    raise RuntimeError("Virtual recorders failed to connect")
                time.sleep(.005)
            group.start_session("Paired run")
            strap, watch = sensors["ble"], sensors["http"]
            first = {r.ts: r.value for r in DEFAULT[0].readings(start, seconds)}
            for i, row in enumerate(DEFAULT[1].readings(start, seconds)):
                if row.metric != "heart_rate_bpm":
                    continue
                clock[0] = row.ts
                if i == 60:
                    strap.stop()
                if i == 70:
                    strap.start()
                if i == 75:
                    group.mark("lap")
                if row.ts in first:
                    strap.sample(row.ts, first[row.ts], [round(60000/first[row.ts])])
                watch.sample(row.ts, row.value)
            clock[0] = start + timedelta(seconds=seconds)
            group.stop_session()
        with closing(Reader(path)) as reader:
            sessions = reader.sessions()
            if sessions["total"] != 2 or sessions["activity_total"] != 1:
                raise RuntimeError("Expected two recordings in one activity")
            with reader.db.session() as conn:
                routes = dict(conn.execute("""
                    SELECT s.vendor, s.id||':'||d.id FROM devices d JOIN sources s ON s.id=d.source_id"""))
            spec = dict(metric="heart_rate_bpm", view="unified", context="all",
                        primary=routes["ble"], secondary=routes["http"], days=7)
            writer.device_change("preference", selection=spec).result(10)
            result = reader.tools.call("get_timeseries", dict(
                metric="heart_rate_bpm", view="preferred", start=iso_utc(start),
                end=iso_utc(clock[0]), quality=True))
            if (result["n"] != seconds or result["fallback_count"] != 10 or
                    result["coverage"][routes["ble"]]["longest_gap_s"] != 10 or
                    writer.dropped or writer.rejected):
                raise RuntimeError("Dual replay verification failed")
    return path


def seed_baseline(path, writer):
    """A separate demo-only history, including a missing night and a real zero."""
    from ticker import config
    zone = config.local_zone()
    today = now_utc().astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
    with closing(store.connect(path, migrate_first=False)) as conn:
        sid = store.ensure_source(conn, "import", "simulator", "Sample history")
    rows = []
    for offset in range(1, 30):
        day = today - timedelta(days=offset)
        if offset != 8:
            rows.append(Observation("resting_heart_rate_bpm", day + timedelta(hours=6),
                                    58 if offset == 1 else 55 + round(2*math.sin(offset))))
        rows.append(Observation("steps", day, 0 if offset == 15 else 6200 + (offset*1973) % 6800,
                                day+timedelta(days=1)))
    writer.insert_observations(sid, rows)
    writer.rebuild_rollups()
    if not writer.flush():
        raise RuntimeError("Could not save demo trend history")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="New directory, never an existing Ticker folder")
    parser.add_argument("--seconds", type=int, default=300)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--dual", action="store_true", help="Record simultaneous virtual BLE and HTTP streams")
    modes.add_argument("--replay", action="store_true", help="Test live, FIT, mock cloud and saved rules")
    args = parser.parse_args()
    print((dual if args.dual else replay if args.replay else simulate)(args.directory, seconds=args.seconds))
