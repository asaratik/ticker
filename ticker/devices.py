"""Read-only, explicit device views. Session device denotes the recorder only."""

from collections import Counter, defaultdict
from statistics import fmean

from ticker.model import iso_utc, parse_iso

LIMIT = 200_000
HR = "heart_rate_bpm"
JOIN = """
 FROM observations o
 JOIN metrics m ON m.id=o.metric_id
 JOIN sources s ON s.id=o.source_id
 LEFT JOIN sessions r ON r.id=o.session_id AND r.source_id=s.id
 LEFT JOIN devices d ON d.id=r.device_id AND d.source_id=s.id
"""


def streams(conn, metric):
    rows = conn.execute("""
        SELECT s.id, s.display_name, d.id, d.name, MAX(o.ts)
        """ + JOIN + " WHERE m.name=? GROUP BY s.id,d.id ORDER BY s.id,d.id", (metric,))
    return [{"key": f"{sid}:{did or 0}", "name": f"{name or 'Unknown recorder'} · {source}",
             "source_id": sid, "device_id": did, "last": last}
            for sid, source, did, name, last in rows]


def _key(value):
    if not isinstance(value, str):
        raise ValueError("Select a recording stream")
    parts = value.split(":")
    if len(parts) != 2 or any(not p.isdecimal() or len(p) > 18 for p in parts):
        raise ValueError("Expected source:device from the device list")
    return tuple(map(int, parts))


def _sample(rows, limit):
    if len(rows) <= limit:
        return rows
    return [rows[i * (len(rows) - 1) // (limit - 1)] for i in range(limit)]


def view(conn, metric, start, end, zone, mode, primary, secondary, limit):
    """Select before thinning. Never infer that different recorders are independent."""
    if mode not in ("device", "unified", "compare"):
        raise ValueError("Choose device, unified or compare")
    keys = [primary] if mode == "device" else [primary, secondary]
    if len(keys) == 2 and (primary == secondary or metric not in (HR, "steps")):
        raise ValueError("Choose distinct streams for heart rate or steps")
    data = []
    names = {}
    unit = ""
    for key in keys:
        sid, did = _key(key)
        if key != f"{sid}:{did}":
            raise ValueError("Invalid stream identifier")
        rows = conn.execute("""
            SELECT o.ts,o.value,o.end_ts,s.display_name,d.name,m.unit
            """ + JOIN + """
            WHERE m.name=? AND o.source_id=? AND COALESCE(d.id,0)=?
              AND o.ts>=? AND o.ts<? ORDER BY o.ts,o.id LIMIT ?
            """, (metric, sid, did, iso_utc(start), iso_utc(end), LIMIT + 1)).fetchall()
        if len(rows) > LIMIT:
            raise ValueError("Too many device samples. Select a shorter range.")
        if not rows:
            known = conn.execute(
                "SELECT 1 FROM sources s LEFT JOIN devices d ON d.source_id=s.id "
                "WHERE s.id=? AND (?=0 OR d.id=?) LIMIT 1", (sid, did, did)).fetchone()
            if not known:
                raise ValueError("Unknown recorder. List devices again.")
        else:
            _, _, _, source, device, unit = rows[0]
            names[key] = f"{device or 'Unknown recorder'} · {source}"
        data.append(rows)
    result = dict(mode=mode, metric=metric, unit=unit, streams=names,
                  columns=["time", "value", "stream"], counts=dict(zip(keys, map(len, data))))
    if mode == "device":
        selected = [[r[0], r[1], primary] for r in data[0]]
    else:
        buckets = defaultdict(dict)
        for key, rows in zip(keys, data):
            last_end = None
            for ts, value, stop, *_ in rows:
                instant = parse_iso(ts)
                if metric == HR:
                    # Last value per recorder per UTC second.
                    buckets[instant.replace(microsecond=0)][key] = [ts, value, key]
                else:
                    if last_end and instant < last_end:
                        raise ValueError("Overlapping step intervals. Inspect one device.")
                    last_end = parse_iso(stop) if stop else None
                    day = instant.astimezone(zone).date()
                    buckets[day].setdefault(key, []).append((ts, value, stop))
        if metric == "steps":
            # Never combine daily totals and intervals, including within a stream.
            for group in buckets.values():
                for key, intervals in group.items():
                    total = 0
                    for ts, value, stop in intervals:
                        if len(intervals) > 1 and (not stop or stop <= ts):
                            raise ValueError("Ambiguous step intervals. Inspect one device.")
                        total += value
                    group[key] = [intervals[0][0], total, key]
        ordered = [buckets[k] for k in sorted(buckets)]
        result["alignment"] = "UTC second" if metric == HR else "local start day, window only"
        if mode == "compare":
            differences = [abs(b[primary][1] - b[secondary][1]) for b in ordered if len(b) == 2]
            result.update(comparison_sampled=sum(secondary in b for b in ordered) > limit,
                          paired=len(differences),
                          mean_absolute_difference=round(fmean(differences), 2) if differences else None,
                          comparison=_sample([b[secondary] for b in ordered if secondary in b], limit))
            selected = [b[primary] for b in ordered if primary in b]
        else:
            selected = [b.get(primary) or b[secondary] for b in ordered]
            result["fallback_count"] = sum(r[2] == secondary for r in selected)
    result.update(rows=_sample(selected, limit), n=len(selected),
                  selected_counts=dict(Counter(r[2] for r in selected)),
                  sampled=len(selected) > limit)
    if selected and mode == "unified" and metric == "steps":
        result["total"] = sum(r[1] for r in selected)
    return result


def candidates(rows, selected):
    """Suggest only closed exercise recordings on distinct routes. Never auto-merge."""
    target = next((row for row in rows if row[0] == selected), None)
    if not target or target[1] not in ("manual", "workout") or not target[6]:
        return []
    return [row for row in rows
            if row[1] in ("manual", "workout") and row[6] and row[3:5] != target[3:5]
            and abs((parse_iso(row[5]) - parse_iso(target[5])).total_seconds()) <= 30
            and abs((parse_iso(row[6]) - parse_iso(target[6])).total_seconds()) <= 30
            and parse_iso(row[5]) < parse_iso(target[6])
            and parse_iso(target[5]) < parse_iso(row[6])]
