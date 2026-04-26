from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import RunRepo, RunRecord, StageRepo, StageRecord


@pytest.fixture
def conn_with_run(tmp_path: Path):
    db_path = tmp_path / "state.db"
    db.migrate(db_path)
    c = db.connect(db_path)
    RunRepo(c).insert(RunRecord(
        video_id="vid", channel="c", topic="t", status="running",
        created_at=1, output_dir="x",
    ))
    yield c
    c.close()


def test_upsert_inserts_then_updates(conn_with_run):
    repo = StageRepo(conn_with_run)
    repo.upsert(StageRecord(video_id="vid", name="script_generation", status="running"))
    repo.upsert(StageRecord(
        video_id="vid", name="script_generation", status="completed",
        progress=1.0, finished_at=100,
    ))
    stages = repo.list("vid")
    assert len(stages) == 1
    assert stages[0].status == "completed"
    assert stages[0].progress == 1.0


def test_list_returns_in_insertion_order(conn_with_run):
    repo = StageRepo(conn_with_run)
    for name in ["script_generation", "audio_production", "video_clip_generation"]:
        repo.upsert(StageRecord(video_id="vid", name=name, status="pending"))
    names = [s.name for s in repo.list("vid")]
    assert names == ["script_generation", "audio_production", "video_clip_generation"]


def test_update_progress(conn_with_run):
    repo = StageRepo(conn_with_run)
    repo.upsert(StageRecord(video_id="vid", name="audio_production", status="running"))
    repo.update_progress("vid", "audio_production", 0.42, "chunk 12/27")
    stages = repo.list("vid")
    assert stages[0].progress == 0.42
    assert stages[0].message == "chunk 12/27"


def test_upsert_preserves_started_at_on_transition(conn_with_run):
    """running -> completed must not wipe started_at (COALESCE pattern)."""
    repo = StageRepo(conn_with_run)
    repo.upsert(StageRecord(video_id="vid", name="script_generation",
                            status="running", started_at=100))
    repo.upsert(StageRecord(video_id="vid", name="script_generation",
                            status="completed", progress=1.0, finished_at=200))
    stages = repo.list("vid")
    assert stages[0].started_at == 100  # preserved
    assert stages[0].finished_at == 200
    assert stages[0].status == "completed"


def test_fk_cascade_deletes_stages(conn_with_run):
    """Deleting a run should cascade to its stages."""
    repo = StageRepo(conn_with_run)
    repo.upsert(StageRecord(video_id="vid", name="script_generation", status="running"))
    conn_with_run.execute("DELETE FROM runs WHERE video_id = 'vid'")
    assert repo.list("vid") == []
