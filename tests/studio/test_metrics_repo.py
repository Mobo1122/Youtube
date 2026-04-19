from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import YoutubeMetricsRepo, YtDaily


@pytest.fixture
def conn(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    c = db.connect(dbp)
    yield c
    c.close()


def test_upsert_then_replace(conn):
    repo = YoutubeMetricsRepo(conn)
    repo.upsert(YtDaily(youtube_video_id="yt1", date="2026-04-18",
                        views=1000, watch_time_min=500.0, avg_view_duration=30.0,
                        impressions=10000, ctr=0.10, subs_gained=5))
    repo.upsert(YtDaily(youtube_video_id="yt1", date="2026-04-18",
                        views=1500, watch_time_min=700.0, avg_view_duration=28.0,
                        impressions=12000, ctr=0.125, subs_gained=7))
    rows = repo.for_video("yt1")
    assert len(rows) == 1
    assert rows[0].views == 1500


def test_upsert_preserves_existing_non_null_on_partial_update(conn):
    """A second upsert with NULL fields must not wipe prior non-null values."""
    repo = YoutubeMetricsRepo(conn)
    repo.upsert(YtDaily(youtube_video_id="yt1", date="2026-04-18",
                        views=1000, impressions=10000, ctr=0.10))
    # Partial second update — only views
    repo.upsert(YtDaily(youtube_video_id="yt1", date="2026-04-18", views=1200))
    rows = repo.for_video("yt1")
    assert rows[0].views == 1200            # updated
    assert rows[0].impressions == 10000     # preserved
    assert rows[0].ctr == 0.10              # preserved
