"""YouTube Reporting API — per-video thumbnail impressions and CTR.

The Analytics API (yt_analytics.py) can't return impressions/CTR, so this pulls
the bulk ``channel_reach_basic_a1`` report instead. It works by creating one
reporting job per channel (once); YouTube then drops a daily CSV that we
download and fold into ``yt_metrics_daily``. Reports only exist from the day
the job was created, and the first one arrives a day or two later.

Uses the same token scope as yt_analytics (yt-analytics.readonly).
"""
from __future__ import annotations

import csv
import io
import logging
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional, TypeVar

from src.studio.repos import YoutubeMetricsRepo, YtDaily

logger = logging.getLogger(__name__)
T = TypeVar("T")

REPORT_TYPE = "channel_reach_basic_a1"
# The Reporting API allows 60 requests/minute per Cloud project, shared by all
# channels. A new job's first sync downloads ~30 backfilled daily reports, so
# the first run hits that limit; waiting out the minute is all it takes.
_RATE_LIMIT_WAIT_S = 65
_RATE_LIMIT_TRIES = 5
JOB_NAME = "studio-reach"


def build_reporting_service(token_path: Path):
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(str(token_path))
    return build("youtubereporting", "v1", credentials=creds, cache_discovery=False)


def with_rate_limit_retry(fn: Callable[[], T], sleep: Callable[[float], None] = time.sleep) -> T:
    """Call ``fn``; on HTTP 429 wait for the quota minute to reset and retry."""
    from googleapiclient.errors import HttpError

    for attempt in range(1, _RATE_LIMIT_TRIES + 1):
        try:
            return fn()
        except HttpError as exc:
            if getattr(exc.resp, "status", None) != 429 or attempt == _RATE_LIMIT_TRIES:
                raise
            logger.info("Reporting API rate limit hit; waiting %ss", _RATE_LIMIT_WAIT_S)
            sleep(_RATE_LIMIT_WAIT_S)
    raise AssertionError("unreachable")


def ensure_job(service) -> str:
    """Return this channel's reach-report job id, creating the job if needed."""
    for job in with_rate_limit_retry(service.jobs().list().execute).get("jobs", []):
        if job.get("reportTypeId") == REPORT_TYPE:
            return job["id"]
    job = with_rate_limit_retry(service.jobs().create(
        body={"reportTypeId": REPORT_TYPE, "name": JOB_NAME}
    ).execute)
    logger.info("Created YouTube reporting job %s (%s)", job["id"], REPORT_TYPE)
    return job["id"]


def parse_reach_csv(text: str) -> list[YtDaily]:
    """Collapse the per-country/per-audience rows into one row per video-day.

    Impressions are summed; CTR is the impression-weighted mean (None when a
    day had no impressions). Only reach fields are set so the COALESCE upsert
    leaves the Analytics columns (views, watch time) untouched.
    """
    if not text.strip():
        return []
    impressions: dict[tuple[str, str], int] = defaultdict(int)
    clicks: dict[tuple[str, str], float] = defaultdict(float)
    for row in csv.DictReader(io.StringIO(text)):
        vid, day = row.get("video_id"), row.get("date", "")
        if not vid or len(day) != 8:
            continue
        key = (vid, f"{day[:4]}-{day[4:6]}-{day[6:]}")
        n = int(float(row.get("video_thumbnail_impressions") or 0))
        ctr = float(row.get("video_thumbnail_impressions_ctr") or 0)
        impressions[key] += n
        clicks[key] += n * ctr
    return [
        YtDaily(
            youtube_video_id=vid,
            date=day,
            impressions=n,
            ctr=(clicks[(vid, day)] / n) if n else None,
        )
        for (vid, day), n in impressions.items()
    ]


def download_report(service, url: str) -> str:
    """Fetch a report CSV via the API's media endpoint (documented pattern)."""
    from googleapiclient.http import MediaIoBaseDownload

    request = service.media().download_media(resourceName="")
    request.uri = url
    buf = io.BytesIO()
    downloader = MediaIoBaseDownload(buf, request, chunksize=4 * 1024 * 1024)
    done = False
    while not done:
        _, done = downloader.next_chunk()
    return buf.getvalue().decode("utf-8")


def sync_channel(
    service,
    db_path: Path,
    days_back: int = 7,
    download: Callable[[object, str], str] = download_report,
) -> int:
    """Ensure the job exists, then merge the last ``days_back`` of reports.

    Re-processing a report is harmless (upsert), so no cursor is stored.
    Returns the number of video-day rows written.
    """
    from src.studio import db

    job_id = ensure_job(service)
    since = (datetime.now(timezone.utc) - timedelta(days=days_back)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    reports = with_rate_limit_retry(
        service.jobs().reports().list(jobId=job_id, createdAfter=since).execute
    ).get("reports", [])
    written = 0
    conn = db.connect(db_path)
    try:
        repo = YoutubeMetricsRepo(conn)
        for report in reports:
            csv_text = with_rate_limit_retry(
                lambda: download(service, report["downloadUrl"])
            )
            for rec in parse_reach_csv(csv_text):
                repo.upsert(rec)
                written += 1
    finally:
        conn.close()
    return written
