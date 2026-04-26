CREATE TABLE IF NOT EXISTS runs (
    video_id          TEXT PRIMARY KEY,
    channel           TEXT NOT NULL,
    topic             TEXT NOT NULL,
    status            TEXT NOT NULL,
    created_at        INTEGER NOT NULL,
    started_at        INTEGER,
    finished_at       INTEGER,
    heartbeat_at      INTEGER,
    failed_stage      TEXT,
    failure_reason    TEXT,
    gate_blocked_on   TEXT,
    output_dir        TEXT NOT NULL,
    youtube_video_id  TEXT,
    total_cost_usd    REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_runs_channel_created ON runs(channel, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
