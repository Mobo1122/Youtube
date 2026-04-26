from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.ui_api import deps
from src.ui_api.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions"
    )
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )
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


def test_approve_script_gate_when_blocked(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.gate_blocked("v1", "script_approval")
    rec.close()
    r = tc.post(
        "/api/runs/v1/gates/script_approval", json={"decision": "approve"}
    )
    assert r.status_code == 202


def test_approve_gate_404_for_missing_run(client):
    tc, _ = client
    r = tc.post(
        "/api/runs/nope/gates/script_approval", json={"decision": "approve"}
    )
    assert r.status_code == 404


def test_approve_gate_409_when_not_blocked(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.close()
    r = tc.post(
        "/api/runs/v1/gates/script_approval", json={"decision": "approve"}
    )
    assert r.status_code == 409


def test_unknown_gate_400(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.gate_blocked("v1", "weird_gate")
    rec.close()
    r = tc.post(
        "/api/runs/v1/gates/weird_gate", json={"decision": "approve"}
    )
    assert r.status_code == 400


def test_gate_invalid_decision_422(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.gate_blocked("v1", "script_approval")
    rec.close()
    r = tc.post(
        "/api/runs/v1/gates/script_approval", json={"decision": "yolo"}
    )
    assert r.status_code == 422  # Pydantic Literal validation


def test_pending_gates_returns_blocked_runs(client):
    tc, dbp = client
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir="x")
    rec.gate_blocked("v1", "script_approval")
    rec.run_started(video_id="v2", channel="c2", topic="t2", output_dir="y")
    rec.close()

    r = tc.get("/api/gates/pending")
    assert r.status_code == 200
    data = r.json()
    assert any(x["video_id"] == "v1" for x in data)
    # v2 is running (not blocked on a gate), so should NOT appear
    assert not any(x["video_id"] == "v2" for x in data)


def test_pending_gates_empty_when_no_gates(client):
    tc, _ = client
    r = tc.get("/api/gates/pending")
    assert r.status_code == 200
    assert r.json() == []
