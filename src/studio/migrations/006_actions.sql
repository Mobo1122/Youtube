CREATE TABLE IF NOT EXISTS actions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    action_type   TEXT NOT NULL,
    payload_json  TEXT NOT NULL,
    created_at    INTEGER NOT NULL,
    consumed_at   INTEGER,
    result        TEXT,
    error         TEXT
);
CREATE INDEX IF NOT EXISTS idx_actions_pending ON actions(consumed_at) WHERE consumed_at IS NULL;
