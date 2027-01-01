"""Durable decisions shared by the desktop and read-only consumers."""

import json
from collections import defaultdict
from datetime import timedelta

from ticker.model import iso_utc, parse_iso


def preferences(conn):
    result = {}
    for metric, context, value in conn.execute(
            "SELECT metric,context,selection FROM device_preferences"):
        result[metric if context == "all" else f"{metric}/{context}"] = json.loads(value)
    groups = defaultdict(list)
    for leader, sid in conn.execute(
            "SELECT leader_id,session_id FROM activity_members ORDER BY leader_id,session_id"):
        if sid != leader:
            groups[leader].append(sid)
    result["groups"] = [[leader, *members] for leader, members in groups.items()]
    return result


def apply_change(conn, sessions, action, values):
    """Called inside one transaction by AsyncStore. No writes from MCP."""
    if action == "alias":
        did = values["device_id"]
        name = values["name"].strip()
        if not name:
            conn.execute("DELETE FROM recorder_aliases WHERE device_id=?", (did,))
        else:
            if len(name) > 80:
                raise ValueError("Use a device name up to 80 characters")
            conn.execute("INSERT INTO recorder_aliases VALUES (?,?) ON CONFLICT(device_id) "
                         "DO UPDATE SET physical_name=excluded.physical_name", (did, name))
    elif action == "preference":
        spec = values["selection"]
        conn.execute("INSERT INTO device_preferences VALUES (?,?,?) "
                     "ON CONFLICT(metric,context) DO UPDATE SET selection=excluded.selection",
                     (spec["metric"], spec.get("context", "all"), json.dumps(spec)))
    elif action == "group":
        members = values["members"]
        if not 2 <= len(members) <= 50 or len(set(members)) != len(members):
            raise ValueError("Select distinct recordings")
        anchor = None
        for sid in members:
            row = conn.execute("SELECT start_ts,end_ts FROM sessions WHERE id=? AND "
                               "kind IN ('manual','workout') AND end_ts IS NOT NULL", (sid,)).fetchone()
            if not row:
                raise ValueError("Only saved exercise recordings can be grouped")
            start, end = map(parse_iso, row)
            if anchor is None:
                anchor = (start, end)
            if (max(start, anchor[0]) >= min(end, anchor[1]) or
                    any(abs(t - a) > timedelta(seconds=30) for t, a in zip((start, end), anchor))):
                raise ValueError("The recordings no longer overlap closely")
            conn.execute("INSERT INTO activity_members VALUES (?,?)", (sid, members[0]))
    elif action == "ungroup":
        conn.execute("DELETE FROM activity_members WHERE leader_id=?", (values["leader"],))
    elif action == "marker":
        sid = sessions.get((values["source"], values["key"]))
        if sid is None:
            raise ValueError("Recording is no longer active")
        conn.execute("INSERT INTO session_events(session_id,ts,kind,elapsed_s) VALUES (?,?,?,?)",
                     (sid, values["ts"], values["kind"], values["elapsed"]))
    else:
        raise ValueError("Unknown device operation")


def recover(conn):
    """Only after acquiring the database lock, before opening any live sources."""
    pending = conn.execute("""
        SELECT r.id,r.start_ts,MAX(o.ts)
        FROM sessions r JOIN sources s ON s.id=r.source_id
        LEFT JOIN observations o ON o.session_id=r.id
        WHERE s.kind='stream' AND r.kind='manual' AND r.end_ts IS NULL
        GROUP BY r.id
    """).fetchall()
    if not pending:
        return 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        for sid, start, last in pending:
            begin = parse_iso(start)
            end = max(begin, parse_iso(last) + timedelta(milliseconds=1)) if last else begin
            conn.execute("UPDATE sessions SET end_ts=? WHERE id=?", (iso_utc(end), sid))
            conn.execute("INSERT INTO session_events(session_id,ts,kind,elapsed_s) "
                         "VALUES (?,?,'recovered',?)", (sid, iso_utc(end), int((end-begin).total_seconds())))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return len(pending)
