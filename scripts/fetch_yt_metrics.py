"""One-shot: pull YouTube Analytics for all runs with a youtube_video_id.

Usage:
    python -m scripts.fetch_yt_metrics                 # all channels
    python -m scripts.fetch_yt_metrics --channel reddit_sleep
    python -m scripts.fetch_yt_metrics --days 7

Requires each channel's OAuth token to have the
'https://www.googleapis.com/auth/yt-analytics.readonly' scope. If that was
added after the token was first issued, re-authenticate the channel by
running an upload (or deleting tokens/{channel}.json and re-authorizing).
"""
from __future__ import annotations

import argparse
import logging

from src.studio import db as studio_db
from src.studio._paths import DB_PATH, PROJECT_ROOT
from src.studio.repos import RunRepo
from src.studio.yt_analytics import fetch_daily_metrics, persist_metrics


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    parser = argparse.ArgumentParser()
    parser.add_argument("--channel", default=None)
    parser.add_argument("--days", type=int, default=28)
    args = parser.parse_args()

    studio_db.migrate(DB_PATH)
    conn = studio_db.connect(DB_PATH)
    try:
        runs = RunRepo(conn).list(channel=args.channel, limit=1000)
    finally:
        conn.close()

    runs_with_yt = [r for r in runs if r.youtube_video_id]
    logging.info("Found %d runs with a YouTube video ID", len(runs_with_yt))

    tokens_dir = PROJECT_ROOT / "tokens"

    total_rows = 0
    for run in runs_with_yt:
        token_path = tokens_dir / f"{run.channel}.json"
        if not token_path.is_file():
            logging.warning(
                "No token for channel %s; skipping %s", run.channel, run.video_id,
            )
            continue
        try:
            rows = fetch_daily_metrics(
                youtube_video_id=run.youtube_video_id,
                token_path=token_path,
                days_back=args.days,
            )
            persisted = persist_metrics(rows, DB_PATH)
            logging.info(
                "%s (%s): %d daily rows",
                run.video_id, run.youtube_video_id, persisted,
            )
            total_rows += persisted
        except Exception:
            logging.exception("Failed to fetch metrics for %s", run.video_id)
    logging.info("Done. Total rows persisted: %d", total_rows)

    # Thumbnail impressions + CTR come from the Reporting API (bulk daily
    # CSVs). First call per channel creates the job; data follows ~1-2 days.
    from src.studio.yt_reporting import build_reporting_service, sync_channel

    reach_rows = 0
    for token_path in sorted(tokens_dir.glob("*.json")):
        try:
            n = sync_channel(build_reporting_service(token_path), DB_PATH)
            logging.info("%s: %d reach rows (impressions/CTR)", token_path.stem, n)
            reach_rows += n
        except Exception:
            logging.exception("Reach report sync failed for %s", token_path.stem)
    logging.info("Reach sync done. Rows: %d", reach_rows)


if __name__ == "__main__":
    main()
