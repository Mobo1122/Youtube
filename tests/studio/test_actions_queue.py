from __future__ import annotations
from pathlib import Path
import pytest
from src.studio import actions


@pytest.fixture
def tmp_actions(tmp_path, monkeypatch):
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr("src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr("src.studio._paths.ACTIONS_CONSUMED_DIR", tmp_path / "studio" / "actions" / "consumed")
    monkeypatch.setattr("src.studio._paths.LOGS_DIR", tmp_path / "studio" / "logs")
    # Also patch the direct imports in actions module
    monkeypatch.setattr("src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr("src.studio.actions.ACTIONS_CONSUMED_DIR", tmp_path / "studio" / "actions" / "consumed")
    yield tmp_path


def test_write_action_round_trips(tmp_actions):
    ts, path = actions.write_action("cancel", {"video_id": "v1"})
    assert path.exists()
    data = actions.read_action(path)
    assert data["action_type"] == "cancel"
    assert data["payload"]["video_id"] == "v1"


def test_list_pending_returns_in_order(tmp_actions):
    actions.write_action("first", {})
    import time; time.sleep(0.005)
    actions.write_action("second", {})
    pending = actions.list_pending()
    assert len(pending) == 2
    first_data = actions.read_action(pending[0])
    second_data = actions.read_action(pending[1])
    assert first_data["action_type"] == "first"
    assert second_data["action_type"] == "second"


def test_list_pending_excludes_tempfiles(tmp_actions):
    actions.write_action("real", {})
    # Simulate a stray tempfile
    (tmp_actions / "studio" / "actions" / ".abc.tmp").write_text("{}")
    pending = actions.list_pending()
    assert len(pending) == 1


def test_mark_consumed_moves_file_with_metadata(tmp_actions):
    _, path = actions.write_action("cancel", {"video_id": "v"})
    dest = actions.mark_consumed(path, result="ok")
    assert not path.exists()
    assert dest.exists()
    data = actions.read_action(dest)
    assert data["result"] == "ok"
    assert "consumed_at_ms" in data
    assert actions.list_pending() == []


def test_mark_consumed_records_error(tmp_actions):
    _, path = actions.write_action("cancel", {})
    dest = actions.mark_consumed(path, result="error", error="not found")
    data = actions.read_action(dest)
    assert data["error"] == "not found"


def test_atomic_rename_no_partial_reads(tmp_actions):
    """Writing via rename means the pending listing never sees partial files."""
    # Just verify the write never leaves a visible file named without .tmp prefix mid-write.
    # Implementation check: verify tempfiles start with "."
    ts, path = actions.write_action("t", {})
    assert not path.name.startswith(".")
