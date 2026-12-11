"""YouTube Analytics API v3 client for pulling per-video daily metrics.

Requires the per-channel OAuth token to have been granted the
'https://www.googleapis.com/auth/yt-analytics.readonly' scope. New scope ==>
user must re-authenticate each channel once after this code ships.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from src.studio.repos import YoutubeMetricsRepo, YtDaily

logger = logging.getLogger(__name__)


# Maps Analytics API metric names -> YtDaily fields
_METRIC_FIELDS = [
    ("views",                   "views"),
    ("estimatedMinutesWatched", "watch_time_min"),
    ("averageViewDuration",     "avg_view_duration"),
    # Not "impressions": Analytics v2 rejects it (Studio / Reporting API only).
    ("subscribersGained",       "subs_gained"),
]


def _build_analytics_service(token_path: Path):
    """Construct the googleapiclient analytics service for a channel.

    Lazy imports so pytest doesn't require google libraries at collection time.
    """
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if not token_path.is_file():
        raise FileNotFoundError(f"token not found: {token_path}")

    creds = Credentials.from_authorized_user_file(str(token_path))
    return build("youtubeAnalytics", "v2", credentials=creds)


def fetch_daily_metrics(
    youtube_video_id: str,
    token_path: Path,
    days_back: int = 28,
) -> list[YtDaily]:
    """Fetch per-day metrics for a single video across the last N days.

    Returns list of YtDaily, one row per day.
    """
    service = _build_analytics_service(token_path)

    end_date = date.today() - timedelta(days=1)
    start_date = end_date - timedelta(days=days_back - 1)

    metrics_str = ",".join(m for m, _ in _METRIC_FIELDS)

    resp = (
        service.reports()
        .query(
            ids="channel==MINE",
            startDate=start_date.isoformat(),
            endDate=end_date.isoformat(),
            metrics=metrics_str,
            dimensions="day",
            filters=f"video=={youtube_video_id}",
        )
        .execute()
    )

    rows = resp.get("rows", [])
    headers = [h.get("name") for h in resp.get("columnHeaders", [])]
    out: list[YtDaily] = []
    for row in rows:
        zipped = dict(zip(headers, row))
        out.append(YtDaily(
            youtube_video_id=youtube_video_id,
            date=zipped.get("day"),
            views=_safe_int(zipped.get("views")),
            watch_time_min=_safe_float(zipped.get("estimatedMinutesWatched")),
            avg_view_duration=_safe_float(zipped.get("averageViewDuration")),
            subs_gained=_safe_int(zipped.get("subscribersGained")),
        ))
    return out


def persist_metrics(rows: list[YtDaily], db_path: Path) -> int:
    """Write rows to the DB. Returns number persisted."""
    from src.studio import db
    conn = db.connect(db_path)
    try:
        repo = YoutubeMetricsRepo(conn)
        for r in rows:
            repo.upsert(r)
        return len(rows)
    finally:
        conn.close()


def _safe_int(v) -> Optional[int]:
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _safe_float(v) -> Optional[float]:
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None
