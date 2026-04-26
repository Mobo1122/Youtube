from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.studio.repos import YoutubeMetricsRepo, YtDaily
from src.ui_api import deps
from src.ui_api.main import app


@pytest.fixture
def client_with_metrics(tmp_path):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(
        video_id="v1", channel="reddit_sleep", topic="Hotel", output_dir="x",
    )
    rec.run_completed("v1", youtube_video_id="yt_abc")
    rec.close()

    conn = studio_db.connect(dbp)
    r = YoutubeMetricsRepo(conn)
    r.upsert(YtDaily(
        youtube_video_id="yt_abc", date="2026-04-17",
        views=500, watch_time_min=240,
    ))
    r.upsert(YtDaily(
        youtube_video_id="yt_abc", date="2026-04-18",
        views=700, watch_time_min=360,
    ))
    conn.close()

    def override():
        c = studio_db.connect(dbp)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_youtube_metrics_rollup(client_with_metrics):
    r = client_with_metrics.get("/api/metrics/youtube")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    row = data[0]
    assert row["youtube_video_id"] == "yt_abc"
    assert row["channel"] == "reddit_sleep"
    assert row["topic"] == "Hotel"
    assert row["video_id"] == "v1"
    assert row["total_views"] == 1200
    assert row["total_watch_time_min"] == pytest.approx(600.0)
    assert row["days_tracked"] == 2


def test_youtube_metrics_filter_by_channel(client_with_metrics):
    r = client_with_metrics.get("/api/metrics/youtube?channel=horror_sleep")
    assert r.status_code == 200
    assert r.json() == []


def test_youtube_metrics_excludes_runs_without_yt_id(tmp_path):
    """Runs that never published should not appear in the rollup."""
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(
        video_id="v_no_yt", channel="reddit_sleep", topic="Unpublished",
        output_dir="x",
    )
    rec.run_completed("v_no_yt")  # no youtube_video_id
    rec.run_started(
        video_id="v_yt", channel="reddit_sleep", topic="Published",
        output_dir="y",
    )
    rec.run_completed("v_yt", youtube_video_id="yt_pub")
    rec.close()

    def override():
        c = studio_db.connect(dbp)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = override
    try:
        client = TestClient(app)
        r = client.get("/api/metrics/youtube")
        assert r.status_code == 200
        data = r.json()
        assert all(row["youtube_video_id"] for row in data)
        assert len(data) == 1
        assert data[0]["youtube_video_id"] == "yt_pub"
        # No metrics recorded yet for this run → zero views, zero days tracked
        assert data[0]["total_views"] == 0
        assert data[0]["days_tracked"] == 0
    finally:
        app.dependency_overrides.clear()
