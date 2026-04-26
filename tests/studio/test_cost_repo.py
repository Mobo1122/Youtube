from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import CostRepo, CostRecord, RunRepo, RunRecord


@pytest.fixture
def conn(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    c = db.connect(dbp)
    RunRepo(c).insert(RunRecord(
        video_id="v", channel="reddit_sleep", topic="t",
        status="running", created_at=1, output_dir="x",
    ))
    yield c
    c.close()


def test_record_and_sum_by_run(conn):
    repo = CostRepo(conn)
    repo.record(CostRecord(video_id="v", stage="audio_production",
                           provider="elevenlabs", units=1000, unit_type="chars",
                           cost_usd=0.30, occurred_at=100))
    repo.record(CostRecord(video_id="v", stage="audio_production",
                           provider="elevenlabs", units=2000, unit_type="chars",
                           cost_usd=0.60, occurred_at=200))
    assert repo.sum_for_run("v") == pytest.approx(0.90)


def test_sum_by_channel_month(conn):
    repo = CostRepo(conn)
    # April 2024 unix timestamp
    repo.record(CostRecord(video_id="v", stage="s", provider="p", units=1,
                           unit_type="u", cost_usd=1.0,
                           occurred_at=1_712_000_000))
    rows = repo.sum_by_channel_month(month="2024-04")
    assert rows[0]["channel"] == "reddit_sleep"
    assert rows[0]["total_usd"] == pytest.approx(1.0)


def test_record_updates_run_total_cost(conn):
    repo = CostRepo(conn)
    repo.record(CostRecord(video_id="v", stage="s", provider="p", units=1,
                           unit_type="u", cost_usd=0.50, occurred_at=100))
    repo.record(CostRecord(video_id="v", stage="s", provider="p", units=1,
                           unit_type="u", cost_usd=0.25, occurred_at=200))
    got = RunRepo(conn).get("v")
    assert got.total_cost_usd == pytest.approx(0.75)


def test_record_is_atomic_on_insert_failure(conn):
    """If the costs INSERT fails, runs.total_cost_usd must not be bumped."""
    # Poison the run reference: delete it so FK fails
    conn.execute("DELETE FROM runs WHERE video_id = 'v'")
    # Re-create a different run to ensure total stays 0
    from src.studio.repos import RunRepo, RunRecord
    RunRepo(conn).insert(RunRecord(video_id="other", channel="c", topic="t",
                                    status="running", created_at=1, output_dir="x"))
    repo = CostRepo(conn)
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        repo.record(CostRecord(video_id="v", stage="s", provider="p", units=1,
                               unit_type="u", cost_usd=1.0, occurred_at=100))
    # Verify: other run's total_cost_usd was not touched
    other = RunRepo(conn).get("other")
    assert other.total_cost_usd == 0.0


def test_sum_by_channel_month_rejects_bad_format(conn):
    repo = CostRepo(conn)
    with pytest.raises(ValueError):
        repo.sum_by_channel_month("2024/04")
    with pytest.raises(ValueError):
        repo.sum_by_channel_month("2024-4")
