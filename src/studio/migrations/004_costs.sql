CREATE TABLE IF NOT EXISTS costs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id      TEXT NOT NULL,
    stage         TEXT NOT NULL,
    provider      TEXT NOT NULL,
    units         REAL NOT NULL,
    unit_type     TEXT NOT NULL,
    cost_usd      REAL NOT NULL,
    occurred_at   INTEGER NOT NULL,
    FOREIGN KEY (video_id) REFERENCES runs(video_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_costs_video ON costs(video_id);
CREATE INDEX IF NOT EXISTS idx_costs_time ON costs(occurred_at);
