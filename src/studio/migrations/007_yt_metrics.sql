CREATE TABLE IF NOT EXISTS yt_metrics_daily (
    youtube_video_id    TEXT NOT NULL,
    date                TEXT NOT NULL,
    views               INTEGER,
    watch_time_min      REAL,
    avg_view_duration   REAL,
    impressions         INTEGER,
    ctr                 REAL,
    subs_gained         INTEGER,
    PRIMARY KEY (youtube_video_id, date)
);
