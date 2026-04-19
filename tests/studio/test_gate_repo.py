from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.repos import GateRepo, RunRepo, RunRecord


@pytest.fixture
def conn(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    c = db.connect(dbp)
    RunRepo(c).insert(RunRecord(
        video_id="v", channel="c", topic="t", status="paused",
        created_at=1, output_dir="x",
    ))
    yield c
    c.close()


def test_peek_returns_none_when_no_decision(conn):
    assert GateRepo(conn).peek_latest("v", "script_approval") is None


def test_record_and_peek_latest(conn):
    repo = GateRepo(conn)
    repo.record("v", "script_approval", "regenerate", notes="too dark", decided_at=100)
    repo.record("v", "script_approval", "approve", notes=None, decided_at=200)
    latest = repo.peek_latest("v", "script_approval")
    assert latest["decision"] == "approve"
    assert latest["decided_at"] == 200


def test_peek_scoped_by_gate(conn):
    repo = GateRepo(conn)
    repo.record("v", "thumbnail_approval", "approve", notes=None, decided_at=100)
    assert repo.peek_latest("v", "script_approval") is None


def test_fk_cascade_deletes_gate_decisions(conn):
    """Deleting a run should cascade to its gate_decisions."""
    repo = GateRepo(conn)
    repo.record("v", "script_approval", "approve", notes=None, decided_at=100)
    conn.execute("DELETE FROM runs WHERE video_id = 'v'")
    assert repo.peek_latest("v", "script_approval") is None
