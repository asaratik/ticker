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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", help="New directory, never an existing Ticker folder")
    parser.add_argument("--seconds", type=int, default=300)
    args = parser.parse_args()
    print(simulate(args.directory, seconds=args.seconds))
