from pathlib import Path
from fastapi.testclient import TestClient
from src.ui_api.main import app


def test_channels_reads_from_yaml_directory(tmp_path, monkeypatch):
    channels_dir = tmp_path / "channels"
    channels_dir.mkdir()
    (channels_dir / "reddit_sleep.yaml").write_text(
        "name: reddit_sleep\ndisplay_name: Midnight Redditor\n"
        "video_length_minutes: 150\n"
    )
    (channels_dir / "example.yaml").write_text("name: example\n")  # excluded

    monkeypatch.setattr("src.ui_api.main.CHANNELS_DIR", channels_dir)
    r = TestClient(app).get("/api/channels")
    assert r.status_code == 200
    names = [c["name"] for c in r.json()]
    assert "reddit_sleep" in names
    assert "example" not in names


def test_channels_returns_display_name_and_length(tmp_path, monkeypatch):
    channels_dir = tmp_path / "channels"
    channels_dir.mkdir()
    (channels_dir / "horror_sleep.yaml").write_text(
        "name: horror_sleep\ndisplay_name: Midnight True Crime\n"
        "video_length_minutes: 120\n"
    )
    monkeypatch.setattr("src.ui_api.main.CHANNELS_DIR", channels_dir)
    r = TestClient(app).get("/api/channels")
    assert r.status_code == 200
    data = r.json()
    assert data[0]["display_name"] == "Midnight True Crime"
    assert data[0]["video_length_minutes"] == 120
