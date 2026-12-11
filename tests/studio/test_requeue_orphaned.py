"""The always-on worker produces one entry at a time, so an entry still in
'generating' at the top of its loop was cut off by a restart: resume it."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from src.studio import manager as manager_module
from src.studio.calendar import CalendarEntry, ContentCalendar


def _entry(entry_id="e1", status="generating", retry_count=0, video_id="vid1"):
    old = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat()
    return CalendarEntry(
        entry_id=entry_id, channel="mythology_sleep", topic="Avalon",
        status=status, scheduled_publish_date="2026-12-12T14:00:00",
        created_at=old, video_id=video_id, retry_count=retry_count,
    )


@pytest.fixture(autouse=True)
def calendar_at_tmp(tmp_path, monkeypatch):
    monkeypatch.setattr(manager_module, "CALENDAR_PATH", tmp_path / "calendar.json")


def test_orphaned_entry_goes_back_to_queue_keeping_its_run():
    cal = ContentCalendar(entries=[_entry()])

    manager_module._requeue_orphaned(cal)

    e = cal.get_entry("e1")
    assert e.status == "planned"
    assert e.video_id == "vid1"  # so production resumes, not restarts
    assert e.retry_count == 1
    assert e.retry_after is None  # eligible straight away


def test_orphan_out_of_retries_is_failed():
    cal = ContentCalendar(entries=[_entry(retry_count=manager_module.MAX_RETRIES - 1)])

    manager_module._requeue_orphaned(cal)

    assert cal.get_entry("e1").status == "failed"


def test_other_statuses_untouched():
    cal = ContentCalendar(entries=[_entry(status="planned"), _entry("e2", status="scheduled")])

    manager_module._requeue_orphaned(cal)

    assert cal.get_entry("e1").status == "planned"
    assert cal.get_entry("e1").retry_count == 0
    assert cal.get_entry("e2").status == "scheduled"
