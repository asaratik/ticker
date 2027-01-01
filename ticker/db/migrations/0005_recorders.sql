-- Preserve original source/recording ids. Unknown origin stays NULL.
ALTER TABLE observations ADD COLUMN recorder_id INTEGER REFERENCES devices(id) ON DELETE SET NULL;
CREATE INDEX idx_recorder_metric_ts ON observations(recorder_id, metric_id, ts)
    WHERE recorder_id IS NOT NULL;

-- A user may explicitly label several recording routes as the same physical
-- device. Do not infer the measuring sensor from the recording device.
CREATE TABLE recorder_aliases (
    device_id INTEGER PRIMARY KEY REFERENCES devices(id) ON DELETE CASCADE,
    physical_name TEXT NOT NULL CHECK(length(trim(physical_name)) BETWEEN 1 AND 80)
);

CREATE TABLE device_preferences (
    metric TEXT NOT NULL REFERENCES metrics(name) ON DELETE CASCADE,
    context TEXT NOT NULL CHECK(context IN ('all', 'workout', 'daily')),
    selection TEXT NOT NULL,
    PRIMARY KEY (metric, context)
) WITHOUT ROWID;

CREATE TABLE activity_members (
    session_id INTEGER PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    leader_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE
);
CREATE INDEX idx_activity_leader ON activity_members(leader_id);

CREATE TABLE session_events (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    ts TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('pause','resume','lap','recovered')),
    elapsed_s INTEGER NOT NULL CHECK(elapsed_s >= 0)
);
CREATE INDEX idx_session_events ON session_events(session_id,id);
