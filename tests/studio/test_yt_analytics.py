from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from src.studio import db as studio_db
from src.studio.yt_analytics import (
    _safe_float,
    _safe_int,
    fetch_daily_metrics,
    persist_metrics,
)


def test_safe_int_handles_none_and_bad_values():
    assert _safe_int(None) is None
    assert _safe_int("nope") is None
    assert _safe_int("42") == 42
    assert _safe_int(17) == 17


def test_safe_float_handles_none_and_bad_values():
    assert _safe_float(None) is None
    assert _safe_float("nope") is None
    assert _safe_float("3.14") == pytest.approx(3.14)
    assert _safe_float(2.5) == pytest.approx(2.5)


def test_fetch_daily_metrics_maps_rows_to_ytdaily(tmp_path):
    fake_resp = {
        "columnHeaders": [
            {"name": "day"},
            {"name": "views"},
            {"name": "estimatedMinutesWatched"},
            {"name": "averageViewDuration"},
            {"name": "subscribersGained"},
        ],
        "rows": [
            ["2026-04-18", 1000, 500.0, 30.0, 10000],
            ["2026-04-17",  900, 480.0, 32.0,  9000],
        ],
    }
    fake_service = MagicMock()
    fake_service.reports().query().execute.return_value = fake_resp

    with patch(
        "src.studio.yt_analytics._build_analytics_service",
        return_value=fake_service,
    ):
        rows = fetch_daily_metrics("yt123", tmp_path / "token.json", days_back=7)
    assert len(rows) == 2
    assert rows[0].youtube_video_id == "yt123"
    assert rows[0].date == "2026-04-18"
    assert rows[0].views == 1000
    assert rows[0].watch_time_min == pytest.approx(500.0)
    assert rows[0].avg_view_duration == pytest.approx(30.0)
    assert rows[0].subs_gained == 10000


def test_fetch_only_requests_metrics_the_analytics_api_accepts(tmp_path):
    # "impressions" is rejected with 400 "Unknown identifier" by YouTube
    # Analytics v2 — it is only in YouTube Studio / the bulk Reporting API.
    fake_service = MagicMock()
    fake_service.reports().query().execute.return_value = {"rows": []}
    with patch(
        "src.studio.yt_analytics._build_analytics_service",
        return_value=fake_service,
    ):
        fetch_daily_metrics("yt123", tmp_path / "token.json", days_back=7)
    metrics = fake_service.reports().query.call_args.kwargs["metrics"].split(",")
    assert "impressions" not in metrics
    assert metrics == ["views", "estimatedMinutesWatched",
                       "averageViewDuration", "subscribersGained"]


def test_fetch_daily_metrics_empty_response(tmp_path):
    fake_resp = {"columnHeaders": [{"name": "day"}, {"name": "views"}], "rows": []}
    fake_service = MagicMock()
    fake_service.reports().query().execute.return_value = fake_resp
    with patch(
        "src.studio.yt_analytics._build_analytics_service",
        return_value=fake_service,
    ):
        rows = fetch_daily_metrics("yt_empty", tmp_path / "token.json")
    assert rows == []


def test_persist_metrics_writes_to_db(tmp_path):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    from src.studio.repos import YtDaily
    rows = [
        YtDaily(youtube_video_id="yt1", date="2026-04-18", views=1000),
        YtDaily(youtube_video_id="yt1", date="2026-04-17", views=900),
    ]
    count = persist_metrics(rows, dbp)
    assert count == 2

    # Round-trip
    from src.studio.repos import YoutubeMetricsRepo
    conn = studio_db.connect(dbp)
    try:
        got = YoutubeMetricsRepo(conn).for_video("yt1")
        assert len(got) == 2
        assert {r.date for r in got} == {"2026-04-17", "2026-04-18"}
    finally:
        conn.close()
