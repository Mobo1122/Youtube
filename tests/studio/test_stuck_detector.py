"""Tests for the studio stuck-entry detector."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from src.studio import manager as manager_module
from src.studio.calendar import CalendarEntry, ContentCalendar
from src.studio.notifier import SlackNotifier


def _entry(
    *,
    entry_id: str = "e1",
    status: str = "generating",
    created_at: str | None = None,
    publish: str = "2026-05-01T14:00:00",
) -> CalendarEntry:
    return CalendarEntry(
        entry_id=entry_id,
        channel="philosophy_sleep",
        topic="topic",
        status=status,
        scheduled_publish_date=publish,
        created_at=created_at or datetime.now(timezone.utc).isoformat(),
    )


@pytest.fixture
def calendar_at_tmp(tmp_path, monkeypatch):
    """Redirect CALENDAR_PATH so _detect_stuck can save without touching the repo."""
    cal_path = tmp_path / "calendar.json"
    monkeypatch.setattr(manager_module, "CALENDAR_PATH", cal_path)
    return cal_path


def test_entry_older_than_2h_is_marked_failed(calendar_at_tmp):
    """With stuck_hours=2.0, a 3h-old generating entry must be flagged."""
    three_hours_ago = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    cal = ContentCalendar(entries=[_entry(created_at=three_hours_ago)])
    notifier = SlackNotifier(webhook_url="")  # disabled, no HTTP

    asyncio.run(manager_module._detect_stuck(cal, notifier, stuck_hours=2.0))

    updated = cal.get_entry("e1")
    assert updated is not None
    assert updated.status == "failed"
    assert "Stuck in generating" in (updated.error_message or "")


def test_entry_younger_than_2h_is_left_alone(calendar_at_tmp):
    """A 1h-old generating entry must remain in generating."""
    one_hour_ago = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    cal = ContentCalendar(entries=[_entry(created_at=one_hour_ago)])
    notifier = SlackNotifier(webhook_url="")

    asyncio.run(manager_module._detect_stuck(cal, notifier, stuck_hours=2.0))

    updated = cal.get_entry("e1")
    assert updated is not None
    assert updated.status == "generating"


def test_default_threshold_is_2_hours():
    """Sanity check that the production default is 2.0, not the legacy 12.0."""
    import inspect

    sig = inspect.signature(manager_module._detect_stuck)
    assert sig.parameters["stuck_hours"].default == 2.0
