from __future__ import annotations
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.ui_api.main import app
from src.ui_api import deps


@pytest.fixture
def client_with_data(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="reddit_sleep", topic="Hotel",
                    output_dir=str(tmp_path / "output" / "v1"))
    rec.stage_started("v1", "script_generation")
    rec.stage_completed("v1", "script_generation")
    rec.record_cost("v1", "script_generation", "anthropic", 5000, "tokens", 0.07)
    rec.close()

    def override():
        conn = studio_db.connect(dbp)
        try:
            yield conn
        finally:
            conn.close()
    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_list_runs_returns_all(client_with_data):
    r = client_with_data.get("/api/runs")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["video_id"] == "v1"
    assert data[0]["channel"] == "reddit_sleep"


def test_list_runs_filters_by_channel(client_with_data):
    r = client_with_data.get("/api/runs?channel=horror_sleep")
    assert r.status_code == 200
    assert r.json() == []


def test_list_runs_filters_by_status(client_with_data):
    r = client_with_data.get("/api/runs?status=failed")
    assert r.status_code == 200
    assert r.json() == []


def test_run_detail_includes_stages_and_costs(client_with_data):
    r = client_with_data.get("/api/runs/v1")
    assert r.status_code == 200
    data = r.json()
    assert data["video_id"] == "v1"
    assert any(s["name"] == "script_generation" and s["status"] == "completed"
               for s in data["stages"])
    assert any(c["provider"] == "anthropic" for c in data["costs"])
    assert isinstance(data["artifacts"], list)


def test_run_detail_404_when_missing(client_with_data):
    r = client_with_data.get("/api/runs/nope")
    assert r.status_code == 404
