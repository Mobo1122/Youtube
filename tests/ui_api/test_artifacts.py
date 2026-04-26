from __future__ import annotations
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.ui_api.main import app
from src.ui_api import deps


@pytest.fixture
def client_with_run(tmp_path):
    out = tmp_path / "output" / "v1"
    out.mkdir(parents=True)
    (out / "script.json").write_text('{"ok": true}')
    (out / "video").mkdir()
    (out / "video" / "final.mp4").write_bytes(b"0" * 1024)

    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(video_id="v1", channel="c", topic="t", output_dir=str(out))
    rec.close()

    def override():
        c = studio_db.connect(dbp)
        try: yield c
        finally: c.close()
    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_artifact_streams_file(client_with_run):
    r = client_with_run.get("/api/runs/v1/artifacts/script.json")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_artifact_nested_path(client_with_run):
    r = client_with_run.get("/api/runs/v1/artifacts/video/final.mp4")
    assert r.status_code == 200
    assert len(r.content) == 1024


def test_artifact_rejects_traversal(client_with_run):
    # URL-encode the '../' segments so httpx doesn't normalize them before send.
    r = client_with_run.get("/api/runs/v1/artifacts/..%2F..%2F..%2Fetc%2Fpasswd")
    assert r.status_code == 400


def test_artifact_404_for_missing_file(client_with_run):
    r = client_with_run.get("/api/runs/v1/artifacts/nope.txt")
    assert r.status_code == 404


def test_artifact_404_for_missing_run(client_with_run):
    r = client_with_run.get("/api/runs/missing/artifacts/x.txt")
    assert r.status_code == 404
