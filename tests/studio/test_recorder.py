from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import db
from src.studio.recorder import StateRecorder


@pytest.fixture
def recorder(tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    r = StateRecorder(db_path=dbp)
    yield r
    r.close()


def test_run_started_inserts_run(recorder):
    recorder.run_started(
        video_id="v", channel="reddit_sleep", topic="The Hotel",
        output_dir="output/reddit_sleep/v",
    )
    run = recorder.get_run("v")
    assert run.status == "running"
    assert run.topic == "The Hotel"
    assert run.channel == "reddit_sleep"
    assert run.heartbeat_at is not None


def test_stage_started_then_completed(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.stage_started("v", "script_generation")
    recorder.stage_completed("v", "script_generation")
    stages = recorder.list_stages("v")
    assert stages[0].status == "completed"
    assert stages[0].finished_at is not None
    assert stages[0].progress == 1.0


def test_stage_failed_marks_run_failed(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.stage_failed("v", "audio_production", reason="401 from elevenlabs")
    run = recorder.get_run("v")
    assert run.status == "failed"
    assert run.failed_stage == "audio_production"
    assert run.failure_reason == "401 from elevenlabs"


def test_stage_progress_updates(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.stage_started("v", "audio_production")
    recorder.stage_progress("v", "audio_production", 0.5, "chunk 12/24")
    stages = recorder.list_stages("v")
    assert stages[0].progress == 0.5
    assert stages[0].message == "chunk 12/24"


def test_record_cost_updates_total(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.record_cost("v", "audio_production", "elevenlabs", 1000, "chars", 0.30)
    recorder.record_cost("v", "audio_production", "elevenlabs", 2000, "chars", 0.60)
    run = recorder.get_run("v")
    assert run.total_cost_usd == pytest.approx(0.90)


def test_gate_block_and_decision(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.gate_blocked("v", "script_approval")
    assert recorder.get_run("v").gate_blocked_on == "script_approval"
    assert recorder.get_run("v").status == "paused"
    assert recorder.peek_gate_decision("v", "script_approval") is None

    recorder.gate_decided("v", "script_approval", "approve", notes=None)
    latest = recorder.peek_gate_decision("v", "script_approval")
    assert latest["decision"] == "approve"

    recorder.gate_unblocked("v")
    assert recorder.get_run("v").gate_blocked_on is None
    assert recorder.get_run("v").status == "running"


def test_heartbeat(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    initial = recorder.get_run("v").heartbeat_at
    # Force different timestamp by sleeping 1.1s (_now uses int seconds)
    import time as _t; _t.sleep(1.1)
    recorder.heartbeat("v")
    assert recorder.get_run("v").heartbeat_at > initial


def test_run_completed_sets_youtube_video_id(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.run_completed("v", youtube_video_id="yt_abc123")
    run = recorder.get_run("v")
    assert run.status == "completed"
    assert run.youtube_video_id == "yt_abc123"
    assert run.finished_at is not None


def test_run_cancelled(recorder):
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder.run_cancelled("v", reason="user cancelled")
    run = recorder.get_run("v")
    assert run.status == "cancelled"
    assert run.failure_reason == "user cancelled"
    assert run.finished_at is not None


# ---- Self-heal for silent UPDATE no-ops on missing parent rows ----------

def test_heartbeat_heals_missing_parent(recorder, caplog):
    import logging
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    # Simulate the runs row being deleted out from under us mid-flight.
    recorder._conn.execute("DELETE FROM runs WHERE video_id = ?", ("v",))
    assert recorder.runs.get("v") is None  # sanity

    with caplog.at_level(logging.WARNING):
        recorder.heartbeat("v")

    row = recorder._conn.execute(
        "SELECT video_id, heartbeat_at, status FROM runs WHERE video_id = ?",
        ("v",),
    ).fetchone()
    assert row is not None
    assert row["heartbeat_at"] is not None
    assert row["status"] == "running"
    assert any(
        r.levelno == logging.WARNING
        and r.name == "src.studio.recorder"
        and "re-creating runs row" in r.message
        for r in caplog.records
    )


def test_run_completed_heals_missing_parent(recorder, caplog):
    import logging
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder._conn.execute("DELETE FROM runs WHERE video_id = ?", ("v",))
    assert recorder.runs.get("v") is None  # sanity

    with caplog.at_level(logging.WARNING):
        recorder.run_completed("v", youtube_video_id="yt_xyz")

    run = recorder.get_run("v")
    assert run is not None
    assert run.status == "completed"
    assert run.finished_at is not None
    assert run.youtube_video_id == "yt_xyz"
    assert any(
        r.levelno == logging.WARNING
        and r.name == "src.studio.recorder"
        and "re-creating runs row" in r.message
        for r in caplog.records
    )


def test_update_status_heals_missing_parent(recorder, caplog):
    import logging
    recorder.run_started(video_id="v", channel="c", topic="t", output_dir="x")
    recorder._conn.execute("DELETE FROM runs WHERE video_id = ?", ("v",))
    assert recorder.runs.get("v") is None  # sanity

    with caplog.at_level(logging.WARNING):
        recorder.run_cancelled("v", reason="user cancelled")

    run = recorder.get_run("v")
    assert run is not None
    assert run.status == "cancelled"
    assert run.failure_reason == "user cancelled"
    assert run.finished_at is not None
    assert any(
        r.levelno == logging.WARNING
        and r.name == "src.studio.recorder"
        and "re-creating runs row" in r.message
        for r in caplog.records
    )
