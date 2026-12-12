"""Content calendar for the Production Studio.

Tracks planned, in-progress, and completed videos across all channels.
Stored as a JSON file with atomic writes for crash resilience.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel

from src.config import ChannelConfig

logger = logging.getLogger(__name__)

# Map of day names to weekday integers (Monday=0 ... Sunday=6)
_DAY_NAME_TO_WEEKDAY: Dict[str, int] = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

Status = Literal[
    "planned", "generating", "uploading", "scheduled", "published", "failed", "skipped"
]


class QualityScores(BaseModel):
    script_score: Optional[float] = None
    script_attempts: int = 0
    thumbnail_score: Optional[float] = None
    thumbnail_attempts: int = 0


class CalendarEntry(BaseModel):
    entry_id: str
    channel: str
    topic: str
    status: Status = "planned"
    scheduled_publish_date: str  # ISO 8601
    video_id: Optional[str] = None
    quality_scores: QualityScores = QualityScores()
    cost_usd: float = 0.0
    error_message: Optional[str] = None
    created_at: str = ""
    completed_at: Optional[str] = None
    # Retry bookkeeping. ``retry_count`` is bumped each time
    # ``_run_production`` raises; if we hit ``MAX_RETRIES`` we give up
    # and mark the entry ``failed``. ``retry_after`` is an ISO-8601
    # timestamp before which the worker should not re-pick the entry —
    # gives transient failures (rate limits, network, ffmpeg flake)
    # a chance to clear without burning a slot.
    retry_count: int = 0
    retry_after: Optional[str] = None


class ContentCalendar(BaseModel):
    version: int = 1
    last_planning_run: Optional[str] = None
    last_digest_date: Optional[str] = None  # YYYY-MM-DD
    entries: List[CalendarEntry] = []

    # ---- Persistence ----

    def save(self, path: Path, *, merge: bool = True) -> None:
        """Save calendar to disk with atomic write.

        With ``merge=True`` (default), preserves any entries on disk whose
        ids we don't have in memory — this is the right behavior during
        normal operation, where a concurrent ``ytstudio plan`` may have
        added new entries. With ``merge=False``, the on-disk file is
        replaced wholesale — the right behavior for cleanup/archive saves
        that intentionally drop entries.
        """
        path.parent.mkdir(parents=True, exist_ok=True)
        if merge and path.exists():
            try:
                disk_data = json.loads(path.read_text())
                disk_entries = [CalendarEntry(**e) for e in disk_data.get("entries", [])]
                in_memory_ids = {e.entry_id for e in self.entries}
                merged_entries = list(self.entries) + [
                    e for e in disk_entries if e.entry_id not in in_memory_ids
                ]
            except (json.JSONDecodeError, Exception) as exc:
                logger.warning("Failed to merge with on-disk calendar (%s); overwriting", exc)
                merged_entries = list(self.entries)
        else:
            merged_entries = list(self.entries)

        out = self.model_copy(update={"entries": merged_entries})
        tmp = path.with_suffix(".tmp")
        tmp.write_text(out.model_dump_json(indent=2))
        tmp.rename(path)

    @classmethod
    def load(cls, path: Path) -> ContentCalendar:
        """Load calendar from disk, returning empty calendar if missing/corrupt."""
        if not path.exists():
            logger.info("No calendar found at %s, creating new one", path)
            return cls()
        try:
            data = json.loads(path.read_text())
            return cls(**data)
        except (json.JSONDecodeError, Exception) as e:
            logger.warning("Corrupt calendar at %s: %s — creating new one", path, e)
            return cls()

    # ---- CRUD ----

    def add_entry(self, entry: CalendarEntry) -> None:
        self.entries.append(entry)

    def update_entry(self, entry_id: str, **fields) -> Optional[CalendarEntry]:
        """Update fields on an existing entry. Returns the entry or None."""
        for entry in self.entries:
            if entry.entry_id == entry_id:
                for key, value in fields.items():
                    setattr(entry, key, value)
                return entry
        return None

    def get_entry(self, entry_id: str) -> Optional[CalendarEntry]:
        for entry in self.entries:
            if entry.entry_id == entry_id:
                return entry
        return None

    def get_entries_by_status(self, status: Status) -> List[CalendarEntry]:
        return [e for e in self.entries if e.status == status]

    def get_entries_by_channel(self, channel: str) -> List[CalendarEntry]:
        return [e for e in self.entries if e.channel == channel]

    # ---- Scheduling ----

    def get_unfilled_slots(
        self,
        channel: ChannelConfig,
        days_ahead: int = 10,
    ) -> List[datetime]:
        """Find publish dates in the next N days that have no calendar entry.

        Compares the channel's upload schedule against existing entries
        to identify dates that still need a video planned.
        """
        schedule = channel.upload_schedule
        if not schedule.days:
            return []

        hour, minute = (int(x) for x in schedule.time.split(":"))

        try:
            import zoneinfo
            tz = zoneinfo.ZoneInfo(schedule.timezone)
        except ImportError:
            try:
                import pytz
                tz = pytz.timezone(schedule.timezone)
            except ImportError:
                from datetime import timezone
                tz = timezone.utc

        allowed_weekdays = set()
        for day_name in schedule.days:
            weekday = _DAY_NAME_TO_WEEKDAY.get(day_name.lower())
            if weekday is not None:
                allowed_weekdays.add(weekday)

        # Generate all schedule dates in the window
        now_in_tz = datetime.now(tz)
        current_date = now_in_tz.date() + timedelta(days=1)
        end_date = current_date + timedelta(days=days_ahead)

        all_dates: List[datetime] = []
        while current_date <= end_date:
            if current_date.weekday() in allowed_weekdays:
                dt = datetime(
                    year=current_date.year,
                    month=current_date.month,
                    day=current_date.day,
                    hour=hour,
                    minute=minute,
                    second=0,
                    tzinfo=tz,
                )
                all_dates.append(dt)
            current_date += timedelta(days=1)

        # Find which dates already have an entry (by date only, ignore time)
        existing_dates = set()
        for entry in self.get_entries_by_channel(channel.name):
            if entry.status in ("planned", "generating", "uploading", "scheduled", "published"):
                try:
                    entry_dt = datetime.fromisoformat(entry.scheduled_publish_date)
                    existing_dates.add(entry_dt.date())
                except ValueError:
                    continue

        return [dt for dt in all_dates if dt.date() not in existing_dates]

    def get_past_topics(self, channel: str, limit: int = 100) -> List[str]:
        """Return recent topics for a channel, for deduplication."""
        channel_entries = self.get_entries_by_channel(channel)
        # Most recent first
        channel_entries.sort(key=lambda e: e.created_at, reverse=True)
        return [e.topic for e in channel_entries[:limit]]

    def get_next_planned(self, stale_days: int = 2) -> Optional[CalendarEntry]:
        """Return the planned entry with the earliest publish date.

        Skips:
        - entries whose ``retry_after`` is still in the future (transient
          backoff after a failure)
        - entries whose ``scheduled_publish_date`` is more than
          ``stale_days`` days in the past — those are zombie planned
          entries (e.g. resurrected from a stale in-memory copy via merge,
          or from a date the channel didn't actually run on). Producing
          them now would mean publishing weeks-old plans on the wrong day
          for the channel cadence. Cleanup marks them ``skipped`` so the
          planner can replan a current slot if needed.
        """
        planned = self.get_entries_by_status("planned")
        if not planned:
            return None
        now_iso = datetime.utcnow().isoformat()
        stale_cutoff = (datetime.utcnow() - timedelta(days=stale_days)).isoformat()
        ready = [
            e for e in planned
            if (not e.retry_after or e.retry_after <= now_iso)
            and e.scheduled_publish_date >= stale_cutoff
        ]
        if not ready:
            return None
        ready.sort(key=lambda e: e.scheduled_publish_date)
        return ready[0]

    def has_active_run(self, channel: str) -> bool:
        """Check if a channel already has a video in production."""
        return any(
            e.channel == channel and e.status == "generating"
            for e in self.entries
        )

    # ---- Cleanup ----

    def archive_old_entries(self, days: int = 30) -> List[CalendarEntry]:
        """Remove entries that are no longer actionable. Returns the removed entries.

        Archives:
          - non-published entries whose completed_at is older than `days`
            (e.g. archived "scheduled" rows that are stale)
          - failed entries whose scheduled_publish_date has already passed
            (no point keeping a failed entry once its slot is gone)

        ``published`` entries are NEVER archived — they reflect actual
        YouTube uploads and the planner uses them as the de-duplication
        source of truth. Removing them re-opens the door to publishing
        the same topic twice.
        """
        cutoff = datetime.utcnow() - timedelta(days=days)
        cutoff_str = cutoff.isoformat()
        now_str = datetime.utcnow().isoformat()

        old: List[CalendarEntry] = []
        for e in self.entries:
            if e.status == "published":
                continue
            if e.completed_at and e.completed_at < cutoff_str:
                old.append(e)
            elif e.status == "failed" and e.scheduled_publish_date < now_str:
                old.append(e)
        self.entries = [e for e in self.entries if e not in old]
        return old


def make_entry_id(channel: str, date: datetime, seq: int = 1) -> str:
    """Generate a unique entry ID."""
    date_str = date.strftime("%Y%m%d")
    return f"cal_{date_str}_{channel}_{seq:03d}"
