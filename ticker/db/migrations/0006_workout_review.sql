-- Keep decisions about different workouts separate from explicit activity links.
CREATE TABLE separate_recordings (
    first_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    second_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    PRIMARY KEY (first_id, second_id),
    CHECK (first_id < second_id)
) WITHOUT ROWID;
CREATE INDEX idx_session_review ON sessions(start_ts,end_ts)
    WHERE kind IN ('manual','workout') AND end_ts IS NOT NULL;

-- Keep one FIT session distance. Location points stay in the original file.
INSERT OR IGNORE INTO metrics(name,unit,value_kind,description)
    VALUES ('distance_m','m','interval','Distance recorded for the workout');
