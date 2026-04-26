from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from src.ui_api.main import app


@pytest.fixture
def client_with_calendar(tmp_path, monkeypatch):
    studio = tmp_path / "studio"
    studio.mkdir()
    (studio / "calendar.json").write_text(json.dumps({
        "entries": [
            {
                "channel": "reddit_sleep",
                "scheduled_at": "2026-04-20T14:00:00-04:00",
                "topic": "Hotel",
                "status": "queued",
            },
        ],
    }))
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", studio)
    monkeypatch.setattr("src.studio.calendar_reader.STUDIO_DIR", studio)
    return TestClient(app)


def test_calendar_endpoint_returns_entries(client_with_calendar):
    r = client_with_calendar.get("/api/calendar")
    assert r.status_code == 200
    data = r.json()
    assert len(data) == 1
    assert data[0]["channel"] == "reddit_sleep"
    assert data[0]["topic"] == "Hotel"
    assert data[0]["status"] == "queued"


def test_calendar_endpoint_filter_by_range(client_with_calendar):
    r = client_with_calendar.get(
        "/api/calendar?from=2026-05-01T00:00:00&to=2026-05-31T00:00:00",
    )
    assert r.status_code == 200
    assert r.json() == []


def test_calendar_endpoint_empty_when_file_missing(tmp_path, monkeypatch):
    # No calendar.json — endpoint must return empty list, not error.
    studio = tmp_path / "studio"
    studio.mkdir()
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", studio)
    monkeypatch.setattr("src.studio.calendar_reader.STUDIO_DIR", studio)
    client = TestClient(app)
    r = client.get("/api/calendar")
    assert r.status_code == 200
    assert r.json() == []
