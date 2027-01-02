"""Offline desktop sandbox. No provider, server, credential or physical-device startup."""

import math
import tempfile
import threading
from pathlib import Path

from ticker.app.desktop_data import Reader
from ticker.app.live_group import LiveGroup
from ticker.app.settings import Settings
from ticker.db import store
from ticker.model import now_utc
from ticker.simulator import VirtualSensor, replay, seed_baseline


class DemoSettings(Settings):
    # Never inherit a pinned live source or device address from the host.
    live_source_pinned = False

    def __init__(self, path):
        super().__init__(path)
        self._values["live_source"] = "ble"

    @property
    def live_source(self):
        return self._values["live_source"]

    ble_address = None


class Pulse(VirtualSensor):
    def __init__(self, kind, out_queue, address=None):
        self.watch = kind == "http"
        super().__init__(kind, out_queue, "SIM-WATCH" if self.watch else "SIM-STRAP")
        self.name = "Virtual watch" if self.watch else "Virtual strap"

    def start(self):
        super().start()
        self.done = threading.Event()
        self.thread = threading.Thread(target=self._run, name="ticker-demo-sensor", daemon=True)
        self.thread.start()

    def _run(self):
        tick = 0
        while not self.done.is_set():
            bpm = round(105 + 18 * math.sin(tick / 14) + 4 * math.sin(tick / 2))
            self.sample(now_utc(), bpm - 3 if self.watch else bpm,
                        [] if self.watch else [round(60000 / bpm)])
            tick += 1
            self.done.wait(1)

    def stop(self):
        self.done.set()
        self.thread.join()
        super().stop()


class DemoRuntime:
    demo = True
    stop_requested = False

    def __init__(self):
        self._temp = tempfile.TemporaryDirectory(prefix="ticker-demo-")
        self.live = self.reader = self.writer = None

    def start(self):
        self.db_path = replay(Path(self._temp.name) / "lab")
        self.settings = DemoSettings.beside(self.db_path)
        self.writer = store.AsyncStore(self.db_path)
        seed_baseline(self.db_path, self.writer)
        self.reader = Reader(self.db_path)
        self.live = LiveGroup(self.settings, self.writer, db_path=self.db_path, make_source=Pulse)
        self.live.start()

    def state(self):
        data = self.reader.tools.call("get_overview", {})
        return {"app": {"db": str(self.db_path)}, "metrics": data["metrics"],
                "sources": data["sources"]}

    def stop(self):
        try:
            if self.live:
                self.live.close()
        finally:
            if self.reader:
                self.reader.close()
            if self.writer:
                self.writer.close()
            self._temp.cleanup()
