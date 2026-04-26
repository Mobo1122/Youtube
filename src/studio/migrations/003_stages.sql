CREATE TABLE IF NOT EXISTS stages (
    video_id      TEXT NOT NULL,
    name          TEXT NOT NULL,
    status        TEXT NOT NULL,
    started_at    INTEGER,
    finished_at   INTEGER,
    progress      REAL NOT NULL DEFAULT 0,
    message       TEXT,
    PRIMARY KEY (video_id, name),
    FOREIGN KEY (video_id) REFERENCES runs(video_id) ON DELETE CASCADE
);
