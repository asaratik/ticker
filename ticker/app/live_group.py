"""Coordinate a strap and a watch without mixing their queues or RR windows."""

import os
import threading
from types import SimpleNamespace

from ticker.app.live import LiveError, LiveMonitor
from ticker.app.settings import LIVE_SOURCES


class LiveGroup:
    """Each transport has its own owner thread and logger. The writer stays shared."""

    def __init__(self, settings, writer, db_path=None, **options):
        self.settings, self.writer = settings, writer
        self.db_path, self.options = db_path, options
        self._lock = threading.RLock()
        self._monitors = {}
        self._closed = False
        self._mode = None

    def start(self):
        with self._lock:
            self._switch(self.settings.live_source)

    def _switch(self, mode):
        if self._closed:
            raise LiveError("Live recording is closed")
        if mode not in LIVE_SOURCES:
            raise LiveError("Choose off, ble, http or both")
        kinds = ("ble", "http") if mode == "both" else (mode,)
        for kind in list(self._monitors):
            if kind not in kinds:
                self._monitors.pop(kind).close()
        for kind in kinds:
            if kind not in self._monitors:
                options = SimpleNamespace(live_source=kind, live_source_pinned=False,
                                          ble_address=self.settings.ble_address if kind == "ble" else None)
                monitor = LiveMonitor(options, self.writer, db_path=self.db_path, **self.options)
                self._monitors[kind] = monitor
                monitor.start()
        self._mode = mode

    def close(self):
        with self._lock:
            self._closed = True
            for monitor in self._monitors.values():
                monitor.close()
            self._monitors.clear()

    def set_source(self, kind):
        kind = (kind or "").strip().lower()
        with self._lock:
            if self.settings.live_source_pinned and kind != self.settings.live_source:
                raise LiveError("HRM_SOURCE is set in the environment")
            if kind != self._mode:
                if any(m.snapshot()["session"] for m in self._monitors.values()):
                    raise LiveError("Stop and save before changing live sources")
                if kind not in LIVE_SOURCES:
                    raise LiveError("Choose off, ble, http or both")
                self.settings.update(live_source=kind)
                self._switch(kind)
            return self.snapshot()

    def choose_bluetooth(self, address):
        """Replace only the BLE input. Keep any paired HTTP listener and token."""
        with self._lock:
            if self.snapshot()["session"]:
                raise LiveError("Stop and save before changing devices")
            if os.environ.get("HRM_DEVICE_ADDRESS"):
                raise LiveError("HRM_DEVICE_ADDRESS is set in the environment")
            mode = "both" if self._mode == "both" else "ble"
            if self.settings.live_source_pinned and mode != self._mode:
                raise LiveError("HRM_SOURCE is set in the environment")
            changes = {"ble_address": address}
            if not self.settings.live_source_pinned:
                changes["live_source"] = mode
            self.settings.update(**changes)
            if "ble" in self._monitors:
                self._monitors.pop("ble").close()
            self._switch(mode)
            return self.snapshot()

    def snapshot(self):
        with self._lock:
            if self._closed or not self._monitors:
                raise LiveError("Live recording is closed")
            channels = {k: m.snapshot() for k, m in self._monitors.items()}
            state = dict(channels["ble"] if self._mode == "both" else next(iter(channels.values())))
            state["pinned"] = self.settings.live_source_pinned
            if self._mode == "both":
                # The main trace and counters are always the strap. Do not pass a
                # watch reading off as a strap reading during a dropout.
                watch = channels["http"]
                state.update(source="both", channels=channels,
                             logging=all(c["logging"] for c in channels.values()))
                if any(c["status"] != "connected" for c in channels.values()):
                    state["status"] = "partial"
                state["error"] = " · ".join(c["error"] for c in channels.values() if c["error"]) or None
                state["message"] = watch["message"] or watch["status"]
                if not state["session"] and watch["session"]:
                    state["session"] = watch["session"]
            return state

    def start_session(self, label=None):
        with self._lock:
            state = self.snapshot()
            if state["session"]:
                raise LiveError("A session is already running")
            if self._mode != "both":
                return self._monitors[self._mode].start_session(label)
            if state["status"] != "connected" or not state["logging"]:
                raise LiveError("Connect both the strap and watch before recording together")
            try:
                streams = [self._monitors[k].begin_pair(label) for k in ("ble", "http")]
                self.writer.device_change("pair_live", streams=streams).result(timeout=10)
            except Exception as exc:
                self._stop_all()
                raise LiveError(f"Could not start both recorders. Check History. {exc}") from exc
            return self.snapshot()

    def mark(self, kind):
        with self._lock:
            if not self.snapshot()["session"]:
                raise LiveError("Choose an active recording")
            completed = []
            try:
                for monitor in self._monitors.values():
                    monitor.mark(kind)
                    completed.append(monitor)
            except LiveError as exc:
                if completed:
                    # Never continue a workout with different pause states.
                    self._stop_all()
                    raise LiveError("Recorder controls lost sync. Both recordings stopped.") from exc
                raise
            return self.snapshot()

    def _stop_all(self):
        errors = []
        for monitor in self._monitors.values():
            try:
                monitor.stop_session()
            except LiveError as exc:
                errors.append(str(exc))
        if not self.writer.flush(timeout=15):
            errors.append("Pending readings could not be saved")
        if errors:
            raise LiveError(" ".join(errors))

    def stop_session(self):
        with self._lock:
            self._stop_all()
            return self.snapshot()
