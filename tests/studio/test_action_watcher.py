from __future__ import annotations
from pathlib import Path
from unittest.mock import patch
import pytest

from src.studio import actions as actions_module
from src.studio import action_watcher
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder


@pytest.fixture
def tmp_env(tmp_path, monkeypatch):
    monkeypatch.setattr("src.studio._paths.DB_PATH", tmp_path / "state.db")
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr("src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr("src.studio._paths.ACTIONS_CONSUMED_DIR", tmp_path / "studio" / "actions" / "consumed")
    monkeypatch.setattr("src.studio._paths.LOGS_DIR", tmp_path / "studio" / "logs")
    monkeypatch.setattr("src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr("src.studio.actions.ACTIONS_CONSUMED_DIR", tmp_path / "studio" / "actions" / "consumed")
    monkeypatch.setattr("src.studio.action_watcher.DB_PATH", tmp_path / "state.db")
    studio_db.migrate(tmp_path / "state.db")
    yield tmp_path


def test_handle_trigger_run_spawns_pipeline(tmp_env):
    _, path = actions_module.write_action("trigger_run", {
        "channel": "reddit_sleep", "topic": "The Hotel",
    })
    with patch("src.studio.action_watcher._spawn_pipeline") as mock_spawn:
        action_watcher._handle_action(path)
    mock_spawn.assert_called_once_with("reddit_sleep", "The Hotel")
    # File should be consumed
    assert not path.exists()


def test_handle_retry_stage_spawns_with_resume(tmp_env):
    _, path = actions_module.write_action("retry_stage", {
        "video_id": "vid_1", "channel": "c", "topic": "t",
    })
    with patch("src.studio.action_watcher._spawn_pipeline") as mock_spawn:
        action_watcher._handle_action(path)
    mock_spawn.assert_called_once_with("c", "t", resume_id="vid_1")
    assert not path.exists()


def test_handle_cancel_is_ignored_by_watcher(tmp_env):
    """Cancel actions are handled inline by the pipeline, not by the watcher."""
    _, path = actions_module.write_action("cancel", {"video_id": "v"})
    with patch("src.studio.action_watcher._spawn_pipeline") as mock_spawn:
        action_watcher._handle_action(path)
    mock_spawn.assert_not_called()
    # File should STILL exist — pipeline process will consume it
    assert path.exists()


def test_handle_unknown_action_marks_error(tmp_env):
    _, path = actions_module.write_action("weird", {})
    action_watcher._handle_action(path)
    assert not path.exists()
    consumed = list((tmp_env / "studio" / "actions" / "consumed").iterdir())
    assert len(consumed) == 1
    data = actions_module.read_action(consumed[0])
    assert data["result"] == "error"


def test_reconcile_marks_stale_heartbeat_as_failed(tmp_env):
    dbp = tmp_env / "state.db"
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.close()

    # Force heartbeat to a stale value
    conn = studio_db.connect(dbp)
    conn.execute("UPDATE runs SET heartbeat_at = 1 WHERE video_id = 'v1'")
    conn.close()

    action_watcher._reconcile_heartbeats()

    rec = StateRecorder(dbp)
    try:
        run = rec.get_run("v1")
        assert run.status == "failed"
        assert run.failure_reason == "heartbeat timeout"
    finally:
        rec.close()
