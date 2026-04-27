"""Read-only accessor for studio/calendar.json.

If the file doesn't exist, returns an empty list — the UI handles empty state.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from pydantic import BaseModel

from src.studio._paths import STUDIO_DIR


def _parse_iso(value: str) -> Optional[datetime]:
    """Parse an ISO-8601 string, returning a tz-aware datetime in UTC.

    Naive datetimes are assumed to be UTC. Returns None on parse failure.
    """
    try:
        ts = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


class CalendarEntry(BaseModel):
    channel: str
    scheduled_at: str  # ISO 8601 string
    topic: str
    status: Optional[str] = None  # optional, e.g. "queued", "completed"


def _calendar_path() -> Path:
    # Look up STUDIO_DIR fresh each call so tests that monkeypatch either
    # `src.studio._paths.STUDIO_DIR` or `src.studio.calendar_reader.STUDIO_DIR`
    # both work.
    from src.studio import _paths as _paths_mod
    return _paths_mod.STUDIO_DIR / "calendar.json"


def _normalise(raw: dict) -> dict:
    """Accept both the studio orchestrator's canonical schema
    (`scheduled_publish_date`) and the simpler `scheduled_at` field this
    reader was originally written for. Returns kwargs for CalendarEntry."""
    if "scheduled_at" not in raw and "scheduled_publish_date" in raw:
        raw = {**raw, "scheduled_at": raw["scheduled_publish_date"]}
    return raw


def load_entries() -> list[CalendarEntry]:
    path = _calendar_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError:
        return []
    raw_entries = data.get("entries", []) if isinstance(data, dict) else data
    out: list[CalendarEntry] = []
    for e in raw_entries:
        try:
            out.append(CalendarEntry(**_normalise(e)))
        except Exception:
            continue  # skip malformed
    return out


def entries_between(
    from_iso: str | None = None,
    to_iso: str | None = None,
) -> list[CalendarEntry]:
    entries = load_entries()
    if from_iso is None and to_iso is None:
        return entries
    start = _parse_iso(from_iso) if from_iso else None
    end = _parse_iso(to_iso) if to_iso else None
    out: list[CalendarEntry] = []
    for e in entries:
        ts = _parse_iso(e.scheduled_at)
        if ts is None:
            continue
        if start and ts < start:
            continue
        if end and ts > end:
            continue
        out.append(e)
    return out
