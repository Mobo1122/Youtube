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
    # Channels dir
    channels_dir = tmp_path / "channels"
    channels_dir.mkdir()
    (channels_dir / "reddit_sleep.yaml").write_text(
        "name: reddit_sleep\ndisplay_name: Midnight Redditor\nvideo_length_minutes: 150\n"
    )
    (channels_dir / "horror_sleep.yaml").write_text(
        "name: horror_sleep\ndisplay_name: Midnight True Crime\nvideo_length_minutes: 120\n"
    )
    monkeypatch.setattr("src.ui_api.main.CHANNELS_DIR", channels_dir)

    # DB
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    # One active run on reddit_sleep, blocked on script approval
    rec.run_started(video_id="v1", channel="reddit_sleep", topic="The Hotel",
                    output_dir=str(tmp_path / "o" / "v1"))
    rec.gate_blocked("v1", "script_approval")
    rec.close()

    def override():
        c = studio_db.connect(dbp)
        try: yield c
        finally: c.close()
    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_dashboard_shape(client_with_data):
    r = client_with_data.get("/api/dashboard")
    assert r.status_code == 200
    data = r.json()
    assert "month_rollup" in data
    assert "channels" in data
    names = [c["name"] for c in data["channels"]]
    assert "reddit_sleep" in names
    assert "horror_sleep" in names


def test_dashboard_surfaces_awaiting_gate(client_with_data):
    r = client_with_data.get("/api/dashboard")
    data = r.json()
    reddit = next(c for c in data["channels"] if c["name"] == "reddit_sleep")
    assert reddit["awaiting_gate"] is not None
    assert reddit["awaiting_gate"]["gate"] == "script_approval"
    assert reddit["awaiting_gate"]["topic"] == "The Hotel"
    # Other channel has no awaiting gate
    horror = next(c for c in data["channels"] if c["name"] == "horror_sleep")
    assert horror["awaiting_gate"] is None


def test_dashboard_empty_state(tmp_path, monkeypatch):
    channels_dir = tmp_path / "channels"
    channels_dir.mkdir()
    monkeypatch.setattr("src.ui_api.main.CHANNELS_DIR", channels_dir)

    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)

    def override():
        c = studio_db.connect(dbp)
        try: yield c
        finally: c.close()
    app.dependency_overrides[deps.get_conn] = override
    try:
        r = TestClient(app).get("/api/dashboard")
        assert r.status_code == 200
        data = r.json()
        assert data["channels"] == []
        assert data["month_rollup"]["runs_completed"] == 0
    finally:
        app.dependency_overrides.clear()
