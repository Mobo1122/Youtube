from __future__ import annotations

import json

import pytest

from src.studio import calendar_reader


@pytest.fixture
def tmp_studio(tmp_path, monkeypatch):
    studio = tmp_path / "studio"
    studio.mkdir()
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", studio)
    monkeypatch.setattr("src.studio.calendar_reader.STUDIO_DIR", studio)
    return studio


def test_empty_when_file_missing(tmp_studio):
    assert calendar_reader.load_entries() == []


def test_loads_entries_shape(tmp_studio):
    (tmp_studio / "calendar.json").write_text(json.dumps({
        "version": 1,
        "entries": [
            {
                "channel": "reddit_sleep",
                "scheduled_at": "2026-04-20T14:00:00-04:00",
                "topic": "Hotel",
                "status": "queued",
            },
            {
                "channel": "horror_sleep",
                "scheduled_at": "2026-04-21T14:00:00-04:00",
                "topic": "Shadow",
            },
        ],
    }))
    entries = calendar_reader.load_entries()
    assert len(entries) == 2
    assert entries[0].channel == "reddit_sleep"
    assert entries[0].status == "queued"
    assert entries[1].status is None


def test_malformed_entry_skipped(tmp_studio):
    (tmp_studio / "calendar.json").write_text(json.dumps({
        "entries": [
            {"scheduled_at": "2026-04-20T14:00:00-04:00"},  # missing channel + topic
            {
                "channel": "c",
                "scheduled_at": "2026-04-20T14:00:00-04:00",
                "topic": "t",
            },
        ],
    }))
    entries = calendar_reader.load_entries()
    assert len(entries) == 1
    assert entries[0].channel == "c"


def test_entries_between_filters(tmp_studio):
    (tmp_studio / "calendar.json").write_text(json.dumps({
        "entries": [
            {
                "channel": "c",
                "scheduled_at": "2026-04-15T14:00:00-04:00",
                "topic": "early",
            },
            {
                "channel": "c",
                "scheduled_at": "2026-04-25T14:00:00-04:00",
                "topic": "late",
            },
        ],
    }))
    out = calendar_reader.entries_between(
        from_iso="2026-04-20T00:00:00-04:00",
        to_iso="2026-04-30T00:00:00-04:00",
    )
    assert len(out) == 1
    assert out[0].topic == "late"


def test_malformed_json_returns_empty(tmp_studio):
    (tmp_studio / "calendar.json").write_text("{not json")
    assert calendar_reader.load_entries() == []


def test_raw_list_json_supported(tmp_studio):
    # Accept a top-level list as an alternative shape.
    (tmp_studio / "calendar.json").write_text(json.dumps([
        {
            "channel": "c",
            "scheduled_at": "2026-04-20T14:00:00-04:00",
            "topic": "t",
        }
    ]))
    entries = calendar_reader.load_entries()
    assert len(entries) == 1
