from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from src.studio import db as studio_db
from src.studio.recorder import StateRecorder
from src.studio.repos import CostRecord, CostRepo
from src.ui_api import deps
from src.ui_api.main import app


@pytest.fixture
def client_with_costs(tmp_path):
    dbp = tmp_path / "state.db"
    studio_db.migrate(dbp)
    rec = StateRecorder(dbp)
    rec.run_started(
        video_id="v1", channel="reddit_sleep", topic="t", output_dir="x",
    )
    rec.close()

    # Manually insert cost rows at a known occurred_at so we can filter by month.
    conn = studio_db.connect(dbp)
    r = CostRepo(conn)
    r.record(CostRecord(
        video_id="v1", stage="audio_production", provider="elevenlabs",
        units=1000, unit_type="chars", cost_usd=0.30,
        occurred_at=1_712_000_000,  # Apr 2024
    ))
    r.record(CostRecord(
        video_id="v1", stage="script_generation", provider="anthropic",
        units=5000, unit_type="tokens", cost_usd=0.07,
        occurred_at=1_712_000_500,
    ))
    conn.close()

    def override():
        c = studio_db.connect(dbp)
        try:
            yield c
        finally:
            c.close()

    app.dependency_overrides[deps.get_conn] = override
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_summary_returns_channel_totals_and_provider_breakdown(client_with_costs):
    r = client_with_costs.get("/api/costs/summary?month=2024-04")
    assert r.status_code == 200
    data = r.json()
    assert data["month"] == "2024-04"
    assert data["total_usd"] == pytest.approx(0.37)
    assert {row["channel"] for row in data["rows"]} == {"reddit_sleep"}
    assert data["by_provider"]["anthropic"] == pytest.approx(0.07)
    assert data["by_provider"]["elevenlabs"] == pytest.approx(0.30)


def test_summary_defaults_to_current_month(client_with_costs):
    r = client_with_costs.get("/api/costs/summary")
    assert r.status_code == 200
    assert "month" in r.json()


def test_summary_empty_for_future_month(client_with_costs):
    r = client_with_costs.get("/api/costs/summary?month=2099-01")
    assert r.status_code == 200
    data = r.json()
    assert data["total_usd"] == 0
    assert data["rows"] == []
    assert data["by_provider"] == {}
