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
