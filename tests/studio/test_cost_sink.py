from __future__ import annotations

import pytest

from src.studio import db
from src.studio.cost_sink import record_cost
from src.studio.recorder import StateRecorder


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    monkeypatch.setattr("src.studio._paths.DB_PATH", dbp)
    monkeypatch.setattr("src.studio.cost_sink.DB_PATH", dbp)
    db.migrate(dbp)
    # Seed a run row (CostRecord FK requires it)
    rec = StateRecorder(dbp)
    rec.run_started(video_id="vid", channel="c", topic="t", output_dir="x")
    rec.close()
    return dbp


def test_record_cost_writes_ledger_and_updates_total(db_path):
    record_cost("vid", "audio_production", "elevenlabs", 1000, "chars", 0.30)
    record_cost("vid", "audio_production", "elevenlabs", 2000, "chars", 0.60)
    rec = StateRecorder(db_path)
    try:
        run = rec.get_run("vid")
        assert run.total_cost_usd == pytest.approx(0.90)
    finally:
        rec.close()


def test_record_cost_with_none_video_id_noop(db_path):
    # Should not crash
    record_cost(None, "s", "p", 1, "u", 0.10)


def test_record_cost_swallows_errors(db_path, monkeypatch):
    """When the DB path doesn't exist / open fails, record_cost should not raise."""
    # Force an error by pointing cost_sink at an invalid path
    import src.studio.cost_sink as cost_sink_mod

    def boom(*args, **kwargs):
        raise RuntimeError("synthetic")

    monkeypatch.setattr(cost_sink_mod.db, "connect", boom)
    record_cost("vid", "stage", "provider", 1, "u", 0.1)  # must not raise
