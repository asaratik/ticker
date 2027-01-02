"""Descriptive summaries of observed samples. Missing days have no value."""

from datetime import date, timedelta
from statistics import median

from ticker.model import parse_iso


class DailyValues:
    """Receive each selected point before the chart thins its display."""

    def __init__(self, zone):
        self.zone = zone
        self.days = {}

    def add(self, row):
        stamp, value, _ = row
        key = parse_iso(stamp).astimezone(self.zone).date().isoformat()
        entry = self.days.get(key)
        if entry is None:
            self.days[key] = [1, value, value, value]
        else:
            entry[0] += 1
            entry[1] = min(entry[1], value)
            entry[2] = max(entry[2], value)
            entry[3] += value

    def values(self):
        return {d: (n, total/n, low, high, total)
                for d, (n, low, high, total) in self.days.items()}


def baseline(values, total, today):
    """Compare the last completed day with up to four preceding calendar weeks."""
    observed = sorted((date.fromisoformat(d), v[4] if total else v[1])
                      for d, v in values.items() if date.fromisoformat(d) < today)
    if not observed:
        return {"days": 0, "minimum_days": 7}
    day, latest = observed[-1]
    history = [v for d, v in observed[:-1] if d >= day - timedelta(days=28)]
    info = dict(day=day.isoformat(), value=round(latest, 2), days=len(history), minimum_days=7)
    if len(history) >= info["minimum_days"]:
        centre = median(history)
        info.update(median=round(centre, 2), delta=round(latest-centre, 2),
                    median_absolute_deviation=round(median(abs(v-centre) for v in history), 2))
    return info


class Coverage:
    """Describe occupied HR seconds inside the observed span. No assumed sampling rate."""

    def __init__(self):
        self.first = self.last = None
        self.rows = self.seconds = self.gaps = self.longest = 0

    def add(self, stamp):
        self.rows += 1
        if self.last == stamp:
            return
        self.seconds += 1
        if self.first is None:
            self.first = stamp
        else:
            gap = stamp - self.last - 1
            if gap > 0:
                self.gaps += 1
                self.longest = max(self.longest, gap)
        self.last = stamp

    def report(self):
        span = self.last - self.first + 1 if self.seconds else 0
        return {"samples": self.rows, "occupied_seconds": self.seconds,
                "same_second_extra": self.rows - self.seconds,
                "span_seconds": span, "empty_seconds": span-self.seconds,
                "gaps": self.gaps, "longest_gap_s": self.longest}
