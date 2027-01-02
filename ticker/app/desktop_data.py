"""Bounded, read-only data for native views; no Qt or HTTP dependency."""

from datetime import timedelta
from pathlib import Path

from ticker.mcp.readonly import ReadOnlyDatabase
from ticker.mcp.tools import Tools
from ticker.model import iso_utc, now_utc, parse_iso

LABELS = {
    "distance_m": "Workout distance", "heart_rate_bpm": "Heart rate", "resting_heart_rate_bpm": "Resting heart rate",
    "hrv_rmssd_ms": "Heart-rate variability", "sleep_duration_s": "Sleep duration",
}


def metric_label(name):
    return LABELS.get(name, name.replace("_", " ").capitalize())


def display_value(value, unit):
    if value is None:
        return "—"
    if unit == "count":
        return f"{value:,.0f} {'step' if value == 1 else 'steps'}"
    if unit == "s":
        minutes = round(value / 60)
        return "{}h {}m".format(minutes // 60, minutes % 60)
    return "{:g} {}".format(round(value, 1), unit or "").strip()


def chart_points(payload):
    """Convert bounded tool rows to coordinates, retaining real time gaps."""
    result = []
    for row in payload.get("rows", []):
        if len(row) < 2 or not isinstance(row[1], (int, float)):
            continue
        try:
            instant = parse_iso(row[0])
        except (ValueError, TypeError):
            continue
        result.append((instant.timestamp(), float(row[1])))
    return result


class Reader:
    def __init__(self, path: Path):
        self.db = ReadOnlyDatabase(path)
        self.tools = Tools(self.db, now=lambda: now_utc())

    def close(self):
        self.db.close()

    def latest(self, adaptive=False):
        """One most recent observation per summary metric, with provenance.

        A latest observation is not necessarily today's observation. The
        native view always displays its timestamp and reporting source.
        """
        rows = []
        with self.db.session() as conn:
            names = ["resting_heart_rate_bpm", "hrv_rmssd_ms", "sleep_duration_s"]
            if adaptive:
                names += ["heart_rate_bpm", "weight_kg", "spo2_pct", "steps"]
            for name in names:
                row = conn.execute(
                    "SELECT o.value, o.ts, s.display_name, m.unit FROM observations o "
                    "JOIN metrics m ON m.id = o.metric_id "
                    "JOIN sources s ON s.id = o.source_id "
                    "WHERE m.name = ? AND o.value IS NOT NULL "
                    "ORDER BY o.ts DESC, o.id DESC LIMIT 1", (name,)).fetchone()
                if adaptive and not row:
                    continue
                rows.append({"metric": name, "label": metric_label(name),
                             "value": row[0] if row else None,
                             "timestamp": row[1] if row else None,
                             "source": row[2] if row else None,
                             "unit": row[3] if row else None})
                if len(rows) == 3:
                    break
        return rows

    def sources(self, metric):
        with self.db.session() as conn:
            return [{"id": sid, "name": name} for sid, name in conn.execute(
                "SELECT DISTINCT s.id, s.display_name FROM sources s "
                "JOIN observations o ON o.source_id = s.id "
                "JOIN metrics m ON m.id = o.metric_id "
                "WHERE m.name = ? ORDER BY s.id", (metric,))]

    def series(self, metric, source_id, days=1, *, end=None, **view):
        if source_id is None and not view:
            return {"rows": [], "unit": "", "source": "Choose a source"}
        end = end or self.tools.now()
        start = end.astimezone(self.tools.zone).replace(
            hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days - 1)
        return self.tools.call("get_timeseries", {
            "metric": metric, **(view or {"source_id": source_id}), "start": iso_utc(start),
            "end": iso_utc(end), "max_points": 300})

    def sessions(self, review=False):
        return self.tools.call("list_sessions", {
            "start": "1970-01-01T00:00:00Z", "limit": 50, "review": review})

    def session(self, session_id):
        result = self.tools.call("get_session", {"session_id": session_id, "max_points": 300})
        with self.db.session() as conn:
            result["fit"] = bool(conn.execute(
                "SELECT 1 FROM sessions WHERE id=? AND external_id LIKE 'fit:%'", (session_id,)).fetchone())
        return result

    def daily(self, metric, context="all"):
        today = self.tools.now().astimezone(self.tools.zone).date()
        return self.tools.call("get_daily_summary", {
            "metrics": [metric], "context": context, "group_by": "day",
            "start": (today - timedelta(days=29)).isoformat(), "end": today.isoformat()})["results"][0]

    def quality(self, metric, source_id, days, **view):
        """Evaluate the visible window on original samples, never on chart pixels."""
        end = self.tools.now()
        if view:
            answer = self.series(metric, None, days, end=end, quality=True, **view)
            if (view["view"] == "unified" and metric == "heart_rate_bpm"
                    and not answer.get("shared_recorder")):
                paired = self.series(metric, None, days, end=end, view="compare", context=view["context"],
                                     primary=view["primary"], secondary=view["secondary"])
                for field in ("paired", "unmatched", "mean_absolute_difference", "estimated_lag_s"):
                    answer[field] = paired.get(field)
            return answer
        entries = self.tools.call("get_timeseries", dict(metric=metric, view="devices"))["devices"]
        choices = [d for d in entries if d["source_id"] == source_id]
        result = dict(metric=metric, counts={}, selected_counts={}, streams={}, coverage={}, truncated=len(choices) > 8)
        for item in choices[:8]:
            detail = self.series(metric, None, days, end=end, quality=True, view="device", primary=item["key"])
            for key in ("counts", "selected_counts", "streams", "coverage"):
                result[key].update(detail.get(key, {}))
        return result

    def route(self, session_id, path):
        from ticker.app.route import preview
        with self.db.session() as conn:
            row = conn.execute("SELECT external_id,start_ts,end_ts FROM sessions WHERE id=?",
                               (session_id,)).fetchone()
        if not row:
            raise ValueError("Recording no longer exists")
        return preview(path, row[0], parse_iso(row[1]), parse_iso(row[2]) if row[2] else None)
