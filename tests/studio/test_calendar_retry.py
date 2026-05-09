"""Tests for the calendar retry/backoff logic."""
from __future__ import annotations

from datetime import datetime, timedelta

from src.studio.calendar import CalendarEntry, ContentCalendar


# Use a publish date one day in the future so it's never caught by
# ``get_next_planned``'s stale-entry filter (which skips planned entries
# scheduled more than 2 days in the past). Hardcoded dates would silently
# rot as the wall clock advances past them.
def _future_publish(offset_days: int = 1) -> str:
    return (datetime.utcnow() + timedelta(days=offset_days)).isoformat()


def _entry(
    entry_id: str,
    *,
    publish: str | None = None,
    status: str = "planned",
    retry_after: str | None = None,
    retry_count: int = 0,
) -> CalendarEntry:
    if publish is None:
        publish = _future_publish()
    return CalendarEntry(
        entry_id=entry_id,
        channel="philosophy_sleep",
        topic=f"topic for {entry_id}",
        status=status,
        scheduled_publish_date=publish,
        retry_count=retry_count,
        retry_after=retry_after,
    )


class TestRetryDefaults:
    def test_new_entry_has_zero_retries_no_backoff(self):
        e = _entry("e1")
        assert e.retry_count == 0
        assert e.retry_after is None


class TestGetNextPlannedSkipsBackoff:
    def test_returns_planned_entry_with_no_backoff(self):
        cal = ContentCalendar(entries=[_entry("e1")])
        nxt = cal.get_next_planned()
        assert nxt is not None
        assert nxt.entry_id == "e1"

    def test_skips_entry_whose_retry_after_is_in_the_future(self):
        future = (datetime.utcnow() + timedelta(minutes=10)).isoformat()
        cal = ContentCalendar(entries=[_entry("e1", retry_after=future)])
        assert cal.get_next_planned() is None

    def test_returns_entry_whose_retry_after_has_elapsed(self):
        past = (datetime.utcnow() - timedelta(minutes=1)).isoformat()
        cal = ContentCalendar(entries=[_entry("e1", retry_after=past)])
        nxt = cal.get_next_planned()
        assert nxt is not None
        assert nxt.entry_id == "e1"

    def test_picks_ready_entry_over_backed_off_one(self):
        future = (datetime.utcnow() + timedelta(hours=1)).isoformat()
        # Backed-off entry has the earlier publish date but should be skipped.
        # Both publish dates are in the future so neither is stale-filtered.
        backed_off = _entry(
            "early-but-backed-off",
            publish=_future_publish(offset_days=1),
            retry_after=future,
        )
        ready = _entry(
            "later-ready", publish=_future_publish(offset_days=5),
        )
        cal = ContentCalendar(entries=[backed_off, ready])
        nxt = cal.get_next_planned()
        assert nxt is not None
        assert nxt.entry_id == "later-ready"

    def test_returns_none_when_all_entries_in_backoff(self):
        future = (datetime.utcnow() + timedelta(minutes=30)).isoformat()
        cal = ContentCalendar(entries=[
            _entry("e1", retry_after=future),
            _entry("e2", retry_after=future),
        ])
        assert cal.get_next_planned() is None
