from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.studio import actions as studio_actions
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.ui_api import deps
from src.ui_api.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    # Redirect studio paths
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions"
    )
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )
    monkeypatch.setattr("src.studio._paths.LOGS_DIR", tmp_path / "studio" / "logs")
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions"
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )

    def override():
        c = studio_db.connect(dbp)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app), dbp
    app.dependency_overrides.clear()


def test_trigger_run_enqueues_action(client):
    tc, _ = client
    r = tc.post("/api/runs", json={"channel": "reddit_sleep", "topic": "The Hotel"})
    assert r.status_code == 202
    data = r.json()
    assert "action_id" in data
    # Action file should be written
    pending = studio_actions.list_pending()
    assert len(pending) == 1
    action_data = studio_actions.read_action(pending[0])
    assert action_data["action_type"] == "trigger_run"
    assert action_data["payload"]["channel"] == "reddit_sleep"


def test_trigger_run_409_when_channel_busy(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(
        video_id="v1",
        channel="reddit_sleep",
        topic="in progress",
        output_dir="x",
    )
    rec.close()
    r = tc.post("/api/runs", json={"channel": "reddit_sleep", "topic": "Another"})
    assert r.status_code == 409


def test_cancel_run_happy_path(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.close()
    r = tc.post("/api/runs/v1/cancel")
    assert r.status_code == 202
    pending = studio_actions.list_pending()
    assert any(
        studio_actions.read_action(p)["action_type"] == "cancel" for p in pending
    )


def test_cancel_run_404_for_missing(client):
    tc, _ = client
    r = tc.post("/api/runs/nope/cancel")
    assert r.status_code == 404


def test_cancel_run_409_when_already_done(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.run_completed("v1")
    rec.close()
    r = tc.post("/api/runs/v1/cancel")
    assert r.status_code == 409


def test_retry_run_happy_path(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.stage_failed("v1", "audio_production", reason="timeout")
    rec.close()
    r = tc.post("/api/runs/v1/retry")
    assert r.status_code == 202
    pending = studio_actions.list_pending()
    assert any(
        studio_actions.read_action(p)["action_type"] == "retry_stage" for p in pending
    )


def test_retry_run_409_if_not_failed(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.close()
    r = tc.post("/api/runs/v1/retry")
    assert r.status_code == 409
