"""Durable decisions shared by the desktop and read-only consumers."""

import json
from collections import defaultdict
from datetime import timedelta

from ticker.model import iso_utc, parse_iso
from ticker.devices import link_conflicts, matches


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
    elif action == "pair_live":
        # Both starts were explicitly requested in one operation. Link the
        # active IDs transactionally, before a crash can split the activity.
        ids = [sessions.get(stream) for stream in values["streams"]]
        if len(ids) != 2 or None in ids or ids[0] == ids[1]:
            raise ValueError("Both live recordings must be active")
        conn.executemany("INSERT INTO activity_members VALUES (?,?)", [(sid, ids[0]) for sid in ids])
    elif action in ("group", "separate", "reconsider"):
        members = values["members"]
        if not 2 <= len(members) <= 50 or len(set(members)) != len(members):
            raise ValueError("Select distinct recordings")
        anchor = None
        for sid in members:
            row = conn.execute("SELECT start_ts,end_ts,source_id,device_id FROM sessions WHERE id=? AND "
                               "kind IN ('manual','workout') AND end_ts IS NOT NULL", (sid,)).fetchone()
            if not row:
                raise ValueError("Only saved exercise recordings can be grouped")
            start, end = map(parse_iso, row[:2])
            if anchor is None:
                anchor = (start, end, row[2:])
                continue
            if row[2:] == anchor[2] or not matches(start, end, anchor[0], anchor[1]):
                raise ValueError("Choose overlapping workouts from different recorders")
            pair = sorted((members[0], sid))
            if action == "separate":
                conn.execute("INSERT OR IGNORE INTO separate_recordings VALUES (?,?)", pair)
            elif action == "reconsider":
                # A possible match can refer to a whole activity. Undo only
                # dismissals between its recordings and the incoming one.
                for first, other in (pair, reversed(pair)):
                    conn.execute("""
                        DELETE FROM separate_recordings
                        WHERE (first_id=? AND second_id IN (
                            SELECT ? UNION SELECT session_id FROM activity_members WHERE leader_id=?))
                           OR (second_id=? AND first_id IN (
                            SELECT ? UNION SELECT session_id FROM activity_members WHERE leader_id=?))
                    """, (first, other, other, first, other, other))
        if action == "group":
            leader = members[0]
            existing = conn.execute("SELECT leader_id FROM activity_members WHERE session_id=?", (leader,)).fetchone()
            if existing and existing[0] != leader:
                raise ValueError("Review the current activity before adding another recording")
            if not existing:
                conn.execute("INSERT INTO activity_members VALUES (?,?)", (leader, leader))
            for sid in members[1:]:
                if conn.execute("SELECT 1 FROM activity_members WHERE session_id=?", (sid,)).fetchone():
                    raise ValueError("This recording already belongs to an activity")
                duplicate, dismissed = link_conflicts(conn, leader, sid)
                if duplicate:
                    raise ValueError("This activity already includes that recorder")
                if dismissed:
                    raise ValueError("These recordings were kept separate. Show dismissed matches first.")
                conn.execute("INSERT INTO activity_members VALUES (?,?)", (sid, leader))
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
