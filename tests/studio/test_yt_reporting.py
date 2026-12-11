"""YouTube Reporting API: thumbnail impressions + CTR (not in Analytics v2)."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from src.studio import db as studio_db
from src.studio.repos import YoutubeMetricsRepo, YtDaily
from src.studio.yt_reporting import (
    REPORT_TYPE,
    ensure_job,
    parse_reach_csv,
    sync_channel,
)

# channel_reach_basic_a1 is split by country / subscribed status etc.;
# one video-day therefore spans several rows.
CSV = """date,channel_id,video_id,live_or_on_demand,subscribed_status,country_code,video_thumbnail_impressions,video_thumbnail_impressions_ctr
20261210,UC1,vidA,on_demand,subscribed,GB,100,0.05
20261210,UC1,vidA,on_demand,not_subscribed,US,300,0.01
20261210,UC1,vidB,on_demand,not_subscribed,US,50,0.0
20261211,UC1,vidA,on_demand,not_subscribed,US,0,0.0
"""


def test_parse_aggregates_rows_per_video_day_with_weighted_ctr():
    rows = {(r.youtube_video_id, r.date): r for r in parse_reach_csv(CSV)}

    a = rows[("vidA", "2026-12-10")]
    assert a.impressions == 400
    # (100*0.05 + 300*0.01) / 400 = 0.02
    assert a.ctr == pytest.approx(0.02)
    assert rows[("vidB", "2026-12-10")].impressions == 50
    assert rows[("vidA", "2026-12-11")].ctr is None  # no impressions -> no CTR
    # Only reach fields are set, so the upsert keeps Analytics' views intact.
    assert a.views is None


def test_parse_ignores_empty_report():
    assert parse_reach_csv("") == []


def test_ensure_job_reuses_existing_job():
    svc = MagicMock()
    svc.jobs().list().execute.return_value = {
        "jobs": [{"id": "j1", "reportTypeId": REPORT_TYPE}]
    }
    assert ensure_job(svc) == "j1"
    svc.jobs().create.assert_not_called()


def test_ensure_job_creates_missing_job():
    svc = MagicMock()
    svc.jobs().list().execute.return_value = {}
    svc.jobs().create().execute.return_value = {"id": "new"}
    assert ensure_job(svc) == "new"
    body = svc.jobs().create.call_args.kwargs["body"]
    assert body["reportTypeId"] == REPORT_TYPE


def test_sync_channel_downloads_reports_and_merges_into_db(tmp_path):
    db_path = tmp_path / "state.db"
    studio_db.migrate(db_path)
    conn = studio_db.connect(db_path)
    YoutubeMetricsRepo(conn).upsert(YtDaily("vidA", "2026-12-10", views=42))
    conn.commit()
    conn.close()

    svc = MagicMock()
    svc.jobs().list().execute.return_value = {"jobs": [{"id": "j1", "reportTypeId": REPORT_TYPE}]}
    svc.jobs().reports().list().execute.return_value = {
        "reports": [{"id": "r1", "downloadUrl": "https://example/r1"}]
    }

    n = sync_channel(svc, db_path, download=lambda svc_, url: CSV)

    assert n == 3
    conn = studio_db.connect(db_path)
    row = {r.date: r for r in YoutubeMetricsRepo(conn).for_video("vidA")}["2026-12-10"]
    conn.close()
    assert row.views == 42          # kept from the Analytics pull
    assert row.impressions == 400   # added from the Reporting API


def test_rate_limit_waits_and_retries():
    from googleapiclient.errors import HttpError

    from src.studio.yt_reporting import with_rate_limit_retry

    class Resp(dict):
        status = 429
        reason = "Too Many Requests"

    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise HttpError(Resp(), b"quota")
        return "ok"

    assert with_rate_limit_retry(flaky, sleep=sleeps.append) == "ok"
    assert len(calls) == 3
    assert sleeps and all(s >= 30 for s in sleeps)


def test_non_rate_limit_errors_are_not_retried():
    from googleapiclient.errors import HttpError

    from src.studio.yt_reporting import with_rate_limit_retry

    class Resp(dict):
        status = 403
        reason = "Forbidden"

    def denied():
        raise HttpError(Resp(), b"no")

    with pytest.raises(HttpError):
        with_rate_limit_retry(denied, sleep=lambda s: None)
