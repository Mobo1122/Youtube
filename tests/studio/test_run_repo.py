from __future__ import annotations

from pathlib import Path

import pytest

from src.studio import db
from src.studio.repos import RunRepo, RunRecord


@pytest.fixture
def conn(tmp_path: Path):
    db_path = tmp_path / "state.db"
    db.migrate(db_path)
    c = db.connect(db_path)
    yield c
    c.close()


def test_insert_then_get_round_trips(conn):
    repo = RunRepo(conn)
    rec = RunRecord(
        video_id="vid_001",
        channel="reddit_sleep",
        topic="The Hotel Corridor",
        status="queued",
        created_at=1_700_000_000,
        output_dir="output/reddit_sleep/vid_001",
    )
    repo.insert(rec)

    got = repo.get("vid_001")
    assert got is not None
    assert got.video_id == "vid_001"
    assert got.channel == "reddit_sleep"
    assert got.status == "queued"


def test_get_missing_returns_none(conn):
    assert RunRepo(conn).get("nope") is None


def test_list_orders_by_created_desc_per_channel(conn):
    repo = RunRepo(conn)
    for ts, vid in [(100, "a"), (300, "b"), (200, "c")]:
        repo.insert(RunRecord(
            video_id=vid, channel="reddit_sleep", topic="t",
            status="completed", created_at=ts, output_dir="x",
        ))
    vids = [r.video_id for r in repo.list(channel="reddit_sleep")]
    assert vids == ["b", "c", "a"]


def test_list_filters_by_status(conn):
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c1", topic="t", status="running",
                          created_at=1, output_dir="x"))
    repo.insert(RunRecord(video_id="b", channel="c1", topic="t", status="completed",
                          created_at=2, output_dir="x"))
    assert [r.video_id for r in repo.list(status="running")] == ["a"]


def test_update_status(conn):
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c1", topic="t", status="running",
                          created_at=1, output_dir="x"))
    repo.update_status("a", status="failed", failed_stage="audio_production",
                       failure_reason="timeout")
    got = repo.get("a")
    assert got.status == "failed"
    assert got.failed_stage == "audio_production"
    assert got.failure_reason == "timeout"


def test_update_heartbeat(conn):
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c1", topic="t", status="running",
                          created_at=1, output_dir="x"))
    repo.update_heartbeat("a", 1_700_000_500)
    assert repo.get("a").heartbeat_at == 1_700_000_500


def test_update_status_preserves_prior_failure_fields(conn):
    """Moving from failed -> completed must not wipe failure_reason if not specified."""
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c", topic="t", status="running",
                          created_at=1, output_dir="x"))
    repo.update_status("a", status="failed", failed_stage="audio_production",
                       failure_reason="timeout")
    # Now mark as completed without providing failure fields
    repo.update_status("a", status="completed", finished_at=100)
    got = repo.get("a")
    assert got.status == "completed"
    assert got.failed_stage == "audio_production"  # preserved
    assert got.failure_reason == "timeout"          # preserved
    assert got.finished_at == 100


def test_list_limit_respects_cap(conn):
    repo = RunRepo(conn)
    for i in range(5):
        repo.insert(RunRecord(video_id=f"v{i}", channel="c", topic="t",
                              status="completed", created_at=i, output_dir="x"))
    assert len(repo.list(limit=3)) == 3


def test_list_with_no_filters_returns_all(conn):
    repo = RunRepo(conn)
    for i in range(3):
        repo.insert(RunRecord(video_id=f"v{i}", channel=f"c{i}", topic="t",
                              status="completed", created_at=i, output_dir="x"))
    assert len(repo.list()) == 3


def test_update_gate_clears_when_none(conn):
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="a", channel="c", topic="t", status="paused",
                          created_at=1, output_dir="x"))
    repo.update_gate("a", "script_approval")
    assert repo.get("a").gate_blocked_on == "script_approval"
    repo.update_gate("a", None)
    assert repo.get("a").gate_blocked_on is None


def test_insert_duplicate_video_id_raises(conn):
    import sqlite3
    repo = RunRepo(conn)
    repo.insert(RunRecord(video_id="dup", channel="c", topic="t", status="running",
                          created_at=1, output_dir="x"))
    with pytest.raises(sqlite3.IntegrityError):
        repo.insert(RunRecord(video_id="dup", channel="c", topic="t", status="running",
                              created_at=2, output_dir="y"))
