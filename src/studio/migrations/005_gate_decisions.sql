CREATE TABLE IF NOT EXISTS gate_decisions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id    TEXT NOT NULL,
    gate        TEXT NOT NULL,
    decision    TEXT NOT NULL,
    notes       TEXT,
    decided_at  INTEGER NOT NULL,
    FOREIGN KEY (video_id) REFERENCES runs(video_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_gates_lookup ON gate_decisions(video_id, gate, decided_at DESC);
