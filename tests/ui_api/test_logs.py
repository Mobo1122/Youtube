from __future__ import annotations
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.ui_api.main import app
from src.ui_api import deps


@pytest.fixture
def client_with_log(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="reddit_sleep", topic="t",
                    output_dir=str(tmp_path / "output" / "v1"))
    rec.close()

    log_dir = tmp_path / "logs" / "reddit_sleep"
    log_dir.mkdir(parents=True)
    (log_dir / "v1.log").write_text("line 1\nline 2\nline 3\n")

    monkeypatch.setattr("src.ui_api.main._LOGS_DIR", tmp_path / "logs")

    def override():
        c = studio_db.connect(dbp)
        try: yield c
        finally: c.close()
    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_logs_endpoint_returns_lines(client_with_log):
    r = client_with_log.get("/api/runs/v1/logs")
    assert r.status_code == 200
    assert r.json()["lines"] == ["line 1", "line 2", "line 3"]


def test_logs_404_for_missing_run(client_with_log):
    assert client_with_log.get("/api/runs/nope/logs").status_code == 404


def test_logs_empty_when_log_file_absent(tmp_path, monkeypatch):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v_nolog", channel="philosophy_sleep",
                    topic="t", output_dir=str(tmp_path / "o"))
    rec.close()
    monkeypatch.setattr("src.ui_api.main._LOGS_DIR", tmp_path / "logs")

    def override():
        c = studio_db.connect(dbp)
        try: yield c
        finally: c.close()
    app.dependency_overrides[deps.get_conn] = override
    try:
        r = TestClient(app).get("/api/runs/v_nolog/logs")
        assert r.status_code == 200
        assert r.json()["lines"] == []
    finally:
        app.dependency_overrides.clear()
