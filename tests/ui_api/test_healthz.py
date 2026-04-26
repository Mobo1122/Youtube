from fastapi.testclient import TestClient
from src.ui_api.main import app

client = TestClient(app)


def test_healthz_returns_ok():
    r = client.get("/api/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_lifespan_migrates_db(tmp_path, monkeypatch):
    """Starting the app with a fresh DB_PATH should migrate on startup."""
    fresh_db = tmp_path / "state.db"
    monkeypatch.setattr("src.ui_api.main.DB_PATH", fresh_db)
    monkeypatch.setattr("src.studio._paths.DB_PATH", fresh_db)

    # The lifespan triggers when we enter the TestClient context manager
    with TestClient(app) as c:
        assert c.get("/api/healthz").status_code == 200

    # Schema should exist now
    import sqlite3
    conn = sqlite3.connect(fresh_db)
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    conn.close()
    assert "runs" in tables
    assert "stages" in tables
    assert "schema_version" in tables
