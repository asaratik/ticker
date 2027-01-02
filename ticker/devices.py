"""Read-only, explicit device views. Session device denotes the recorder only."""

from collections import Counter, defaultdict
from datetime import datetime, time, timedelta, timezone
from itertools import groupby
from math import sqrt

from ticker.insights import Coverage
from ticker.model import iso_utc, parse_iso

STEP_LIMIT = 100_000
HR = "heart_rate_bpm"
JOIN = """
 FROM observations o
 JOIN metrics m ON m.id=o.metric_id
 JOIN sources s ON s.id=o.source_id
 LEFT JOIN sessions r ON r.id=o.session_id AND r.source_id=s.id
 LEFT JOIN devices d ON d.id=COALESCE(o.recorder_id,r.device_id) AND d.source_id=s.id
"""


def distinct_labels(names):
    """Disambiguate matching labels with local keys, never network addresses."""
    counts = Counter(names.values())
    return {key: name if counts[name] == 1 else f"{name} · #{key}"
            for key, name in names.items()}


def streams(conn, metric):
    aliases = dict(conn.execute("SELECT device_id,physical_name FROM recorder_aliases"))
    rows = conn.execute("""
        SELECT s.id, s.display_name, d.id, d.name, MAX(o.ts)
        """ + JOIN + " WHERE m.name=? GROUP BY s.id,d.id ORDER BY s.id,d.id", (metric,))
    items = [{"key": f"{sid}:{did or 0}", "name": f"{aliases.get(did) or name or 'Unknown recorder'} · {source}",
              "alias": aliases.get(did), "source_id": sid, "device_id": did, "last": last}
             for sid, source, did, name, last in rows]
    labels = distinct_labels({item["key"]: item["name"] for item in items})
    for item in items:
        item["name"] = labels[item["key"]]
    return items


def _key(value):
    if not isinstance(value, str):
        raise ValueError("Select a recording stream")
    parts = value.split(":")
    if len(parts) != 2 or any(not p.isdecimal() or len(p) > 18 for p in parts):
        raise ValueError("Expected source:device from the device list")
    return tuple(map(int, parts))


class Trace:
    """Keep the endpoints and a bounded plot while counting every observation."""
    def __init__(self, limit, on_point=None):
        self.on_point = on_point
        self.limit = limit
        self.points = []
        self.counts = Counter()
        self.stride = 1
        self.n = 0
        self.total = 0
        self.low = self.high = self.last = None

    def add(self, row):
        if self.on_point:
            self.on_point(row)
        self.last = row
        value = row[1]
        self.total += value
        self.low = min(self.low, value) if self.n else value
        self.high = max(self.high, value) if self.n else value
        if self.n % self.stride == 0:
            self.points.append(row)
        if len(self.points) > self.limit * 2:
            self.stride *= 2
            self.points = self.points[::2]
        self.counts[row[2]] += 1
        self.n += 1

    def rows(self):
        points = self.points
        if points and points[-1] is not self.last:
            points = points + [self.last]
        if len(points) <= self.limit:
            return points
        return [points[i * (len(points)-1) // (self.limit-1)] for i in range(self.limit)]


class Agreement:
    """Online paired moments. Positive lag means the secondary is later."""
    def __init__(self):
        self.n = self.diff = self.x = self.y = self.xx = self.xy = self.yy = 0

    def add(self, x, y):
        self.n += 1
        self.diff += abs(x-y)
        self.x += x
        self.y += y
        self.xx += x*x
        self.yy += y*y
        self.xy += x*y

    def correlation(self):
        a, b = self.n*self.xx-self.x**2, self.n*self.yy-self.y**2
        if self.n >= 3 and a > 0 and b > 0:
            return round((self.n*self.xy-self.x*self.y) / sqrt(a*b), 5)


def _step_days(rows, zone, end, counts, result):
    days = defaultdict(lambda: defaultdict(list))
    last_end = {}
    result["excluded_boundary_intervals"] = 0
    for i, (ts, value, stop, key) in enumerate(rows):
        if i >= STEP_LIMIT:
            raise ValueError("Too many step intervals. Choose a shorter range.")
        counts[key] += 1
        start = parse_iso(ts)
        finish = parse_iso(stop) if stop else None
        day = start.astimezone(zone).date()
        if finish and finish <= start:
            raise ValueError("Invalid step interval. Inspect one device.")
        # An undelimited total reserves the entire local day. Check the
        # same bounds both within a route and when merging across routes.
        if finish:
            left, right = start, finish
        else:
            left = datetime.combine(day, time.min, zone).astimezone(timezone.utc)
            right = datetime.combine(day + timedelta(days=1), time.min, zone).astimezone(timezone.utc)
        if key in last_end and left < last_end[key]:
            raise ValueError("Overlapping step intervals. Inspect one device.")
        last_end[key] = right
        if finish and finish > end:
            result["excluded_boundary_intervals"] += 1
            continue
        days[day][key].append((left, right, ts, value))
    return days


def _steps(rows, zone, end, keys, counts, result, trace, other, agreement):
    days = _step_days(rows, zone, end, counts, result)
    if result["mode"] == "compare":
        for day in days.values():
            pair = []
            for key, dest in zip(keys, (trace, other)):
                if key in day:
                    total = sum(v for _, _, _, v in day[key])
                    dest.add([day[key][0][2], total, key])
                    pair.append(total)
            if len(pair) == 2:
                agreement.add(*pair)
        return
    # Process a full priority tier before admitting any fallback. Never
    # prorate an interval that only partly overlaps a more trusted recorder.
    taken = []
    discarded = 0
    for key in keys:
        accepted = []
        index = 0
        for group in days.values():
            for left, right, ts, value in group.get(key, []):
                while index < len(taken) and taken[index][1] <= left:
                    index += 1
                if index < len(taken) and taken[index][0] < right:
                    discarded += 1
                    continue
                accepted.append((left, right, [ts, value, key]))
        taken = sorted(taken + accepted, key=lambda r: r[0])
    for _, _, row in taken:
        trace.add(row)
    result.update(total=trace.total if trace.n else None, excluded_overlaps=discarded,
                  alignment="whole non-overlapping intervals")


def _heart(rows, keys, counts, trace, other, result, agreement, coverage):
    compare = result["mode"] == "compare"
    history = {}
    lags = {i: Agreement() for i in range(-5, 6) if i} if compare else {}
    for stamp, group in groupby(rows, key=lambda r: r[0][:19]):
        values = {}
        if compare or coverage:
            t = int(parse_iso(stamp + "Z").timestamp())
        for ts, value, _, key in group:
            if coverage:
                coverage[key].add(t)
            counts[key] += 1
            values[key] = [ts, value, key]
        if not compare:
            trace.add(next(values[k] for k in keys if k in values))
            continue
        first, second = keys
        if first in values:
            trace.add(values[first])
        if second in values:
            other.add(values[second])
        if len(values) == 2:
            agreement.add(values[first][1], values[second][1])
        for lag, stats in lags.items():
            before = history.get(t - abs(lag), {})
            a, b = (before, values) if lag > 0 else (values, before)
            if first in a and second in b:
                stats.add(a[first][1], b[second][1])
        history[t] = values
        if len(history) > 6:
            del history[next(iter(history))]
    if compare:
        scores = [(s.correlation(), -abs(lag), lag) for lag, s in {0: agreement, **lags}.items()
                  if s.n >= max(30, agreement.n * .8) and s.correlation() is not None]
        best = max(scores, default=None)
        result["estimated_lag_s"] = best[2] if best and best[0] >= .7 else None


def view(conn, metric, start, end, zone, mode, primary, secondary, limit,
         fallbacks=None, context="all", *, on_point=None, on_other=None, quality=False):
    """Consolidate a consistent SQLite statement before reducing the plot."""
    if mode not in ("device", "unified", "compare") or context not in ("all", "daily", "workout"):
        raise ValueError("Unknown device view or context")
    if fallbacks is None:
        fallbacks = []
    if not isinstance(fallbacks, list) or len(fallbacks) > 6 or (fallbacks and mode != "unified"):
        raise ValueError("Unified supports up to six additional fallback keys")
    keys = [primary] if mode == "device" else [primary, secondary, *fallbacks]
    if mode == "device" and secondary is not None:
        raise ValueError("Device view takes only a primary recorder")
    if mode != "device" and metric not in (HR, "steps"):
        raise ValueError("Choose heart rate or steps")
    names, aliases, params = {}, {}, []
    for key in keys:
        sid, did = _key(key)
        if key != f"{sid}:{did}" or key in names:
            raise ValueError("Choose distinct recorder keys")
        row = conn.execute("""
            SELECT s.display_name,d.name,a.physical_name FROM sources s
            LEFT JOIN devices d ON d.source_id=s.id AND d.id=?
            LEFT JOIN recorder_aliases a ON a.device_id=d.id
            WHERE s.id=? AND (?=0 OR d.id IS NOT NULL)
        """, (did, sid, did)).fetchone()
        if not row:
            raise ValueError("Unknown recorder. List devices again.")
        source, device, alias = row
        if alias:
            aliases[key] = alias.casefold()
        names[key] = f"{alias or device or 'Unknown recorder'} · {source}"
        params.extend((sid, did))
    shared = len(set(aliases.values())) != len(aliases)
    if mode == "compare" and shared:
        raise ValueError("Same physical recorder on both routes. Choose another device.")
    where = " OR ".join("(o.source_id=? AND COALESCE(d.id,0)=?)" for _ in keys)
    clause = {"all": "", "workout": " AND r.kind IN ('manual','workout')",
              "daily": " AND COALESCE(r.kind,'') NOT IN ('manual','workout')"}[context]
    unit, kind = conn.execute("SELECT unit,value_kind FROM metrics WHERE name=?", (metric,)).fetchone()
    column = "o.text_value" if kind == "categorical" else "o.value"
    rows = conn.execute(f"""
        SELECT o.ts,{column},o.end_ts,o.source_id || ':' || COALESCE(d.id,0)
        """ + JOIN + " WHERE m.name=? AND o.ts>=? AND o.ts<? AND (" + where + ")" +
        clause + " ORDER BY o.ts,o.id", (metric, iso_utc(start), iso_utc(end), *params))
    counts = dict.fromkeys(keys, 0)
    result = dict(mode=mode, context=context, metric=metric, unit=unit, streams=distinct_labels(names),
                  columns=["time", "value", "stream"], counts=counts, shared_recorder=shared,
                  start=iso_utc(start), end=iso_utc(end))
    if kind == "categorical":
        # Preserve complete segments like a source-scoped query. Averaging
        # the numeric placeholders for sleep stages has no meaning.
        segments = []
        for ts, label, stop, key in rows:
            counts[key] += 1
            if len(segments) < limit:
                segments.append([ts, stop, label, key])
        result.update(columns=["start", "end", "value", "stream"], rows=segments,
                      n=counts[primary], selected_counts=dict(counts),
                      sampled=False, truncated=counts[primary] > limit)
        return result
    trace, other, agreement = Trace(limit, on_point), Trace(limit, on_other), Agreement()
    coverage = {k: Coverage() for k in keys} if quality and metric == HR else {}
    if mode == "device":
        for ts, value, _, key in rows:
            counts[key] += 1
            if coverage:
                coverage[key].add(int(parse_iso(ts).timestamp()))
            trace.add([ts, value, key])
    else:
        result["alignment"] = "UTC second" if metric == HR else "local start day"
        if metric == HR:
            _heart(rows, keys, counts, trace, other, result, agreement, coverage)
        else:
            _steps(rows, zone, end, keys, counts, result, trace, other, agreement)
        if mode == "compare":
            result.update(comparison_sampled=other.n > limit, paired=agreement.n,
                          mean_absolute_difference=round(agreement.diff/agreement.n, 2) if agreement.n else None,
                          correlation=agreement.correlation(), comparison=other.rows(),
                          unmatched=[trace.n-agreement.n, other.n-agreement.n])
        else:
            result["fallback_count"] = trace.n - trace.counts[primary]
    if coverage:
        result["coverage"] = {k: v.report() for k, v in coverage.items()}
    selected = {k: trace.counts[k] + other.counts[k] for k in keys}
    result.update(rows=trace.rows(), n=trace.n, selected_counts=selected,
                  sampled=trace.n > limit, minimum=trace.low, maximum=trace.high,
                  mean=round(trace.total/trace.n, 2) if trace.n else None)
    return result


def overlap_seconds(start, end, other_start, other_end):
    """Overlap and the longest recording duration, in seconds."""
    overlap = (min(end, other_end) - max(start, other_start)).total_seconds()
    longest = max((end-start).total_seconds(), (other_end-other_start).total_seconds())
    return overlap, longest


def matches(start, end, other_start, other_end):
    overlap, longest = overlap_seconds(start, end, other_start, other_end)
    offset = max(abs((start-other_start).total_seconds()), abs((end-other_end).total_seconds()))
    return overlap > 0 and offset <= 120 and overlap >= .9 * longest


def link_conflicts(conn, leader, incoming):
    """Enforce a decision made about any member, even after the leader changes."""
    return conn.execute("""
        SELECT MAX(s.source_id=i.source_id AND s.device_id IS i.device_id), COUNT(x.first_id)
        FROM activity_members m
        JOIN sessions s ON s.id=m.session_id
        JOIN sessions i ON i.id=?
        LEFT JOIN separate_recordings x ON x.first_id=min(i.id,s.id) AND x.second_id=max(i.id,s.id)
        WHERE m.leader_id=?
    """, (incoming, leader)).fetchone()


def candidates(rows, selected, recorder_keys=None):
    """Offline helper for clients with a visible page of recordings."""
    target = next((row for row in rows if row[0] == selected), None)
    if not target or target[1] not in ("manual", "workout") or not target[6]:
        return []

    def route(row):
        return (recorder_keys or {}).get(str(row[0]), row[3:5])

    return [row for row in rows
            if row[1] in ("manual", "workout") and row[6] and route(row) != route(target)
            and matches(parse_iso(row[5]), parse_iso(row[6]), parse_iso(target[5]), parse_iso(target[6]))]


def suggestions(conn, rows, keys):
    """Match against the full database, even when the other session is off-page."""
    result = {}
    for sid, kind, _, _, _, start, end, *_ in rows:
        if kind not in ("manual", "workout") or not end:
            continue
        begin, finish = parse_iso(start), parse_iso(end)
        near = timedelta(seconds=120)
        found = []
        # A new recording can join an existing activity via its leader.
        for other, source, device, name, route, a, b, separate, leader in conn.execute("""
            SELECT s.id,s.source_id,s.device_id,COALESCE(a.physical_name,d.name,d.model),src.display_name,
                   s.start_ts,s.end_ts,x.first_id,m.leader_id
            FROM sessions s JOIN sources src ON src.id=s.source_id
            LEFT JOIN devices d ON d.id=s.device_id
            LEFT JOIN recorder_aliases a ON a.device_id=d.id
            LEFT JOIN separate_recordings x ON x.first_id=min(?,s.id) AND x.second_id=max(?,s.id)
            LEFT JOIN activity_members m ON m.session_id=s.id
            WHERE s.kind IN ('manual','workout') AND s.end_ts IS NOT NULL
              AND s.start_ts BETWEEN ? AND ? AND s.id!=?
              AND (m.leader_id IS NULL OR m.leader_id=s.id)
              AND NOT EXISTS(SELECT 1 FROM activity_members WHERE session_id=?)
            ORDER BY s.start_ts,s.id LIMIT 100""",
            (sid, sid, iso_utc(begin-near), iso_utc(begin+near), sid, sid)):
            other_key = f"{source}:{device or 0}"
            if other_key == keys[str(sid)]:
                continue
            left, right = parse_iso(a), parse_iso(b)
            if not matches(begin, finish, left, right):
                continue
            dismissed = separate is not None
            if leader is not None:
                duplicate, conflicts = link_conflicts(conn, leader, sid)
                if duplicate:
                    continue
                dismissed = bool(conflicts)
            overlap, duration = overlap_seconds(begin, finish, left, right)
            found.append(dict(id=other, recorder=other_key, name=name or route, start=a,
                              overlap_pct=round(100*overlap/duration, 1),
                              start_offset_s=round((left-begin).total_seconds()),
                              dismissed=dismissed, existing_activity=leader is not None))
        if found:
            result[str(sid)] = found
    return result
