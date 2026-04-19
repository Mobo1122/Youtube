from fastapi.testclient import TestClient
from src.ui_api.main import app

client = TestClient(app)


def test_healthz_returns_ok():
    r = client.get("/api/healthz")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"
