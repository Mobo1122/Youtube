"""Filesystem-backed action queue.

UI / FastAPI writes action JSON files atomically to studio/actions/.
Consumers (action_watcher daemon or pipeline inline poll) read + mark-consumed.

Filename convention: {unix_ms}-{action_type}-{uuid}.json
"""
from __future__ import annotations

import json
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Optional

from src.studio._paths import ACTIONS_DIR, ACTIONS_CONSUMED_DIR, ensure_studio_dirs

logger = logging.getLogger(__name__)


def write_action(action_type: str, payload: dict) -> tuple[int, Path]:
    """Write an action file atomically. Returns (unix_ms, path)."""
    ensure_studio_dirs()
    ts_ms = int(time.time() * 1000)
    uid = uuid.uuid4().hex[:8]
    fname = f"{ts_ms}-{action_type}-{uid}.json"
    final_path = ACTIONS_DIR / fname

    # Write to tempfile in same dir, then rename (atomic on same filesystem)
    tmp_path = ACTIONS_DIR / f".{fname}.tmp"
    tmp_path.write_text(json.dumps({
        "action_type": action_type,
        "payload": payload,
        "created_at_ms": ts_ms,
    }, indent=2))
    os.replace(tmp_path, final_path)
    return ts_ms, final_path


def list_pending() -> list[Path]:
    """Return action file paths in creation order (by filename)."""
    if not ACTIONS_DIR.exists():
        return []
    return sorted(
        p for p in ACTIONS_DIR.iterdir()
        if p.is_file() and p.suffix == ".json" and not p.name.startswith(".")
    )


def read_action(path: Path) -> dict:
    return json.loads(path.read_text())


def consume_cancel(video_id: str) -> bool:
    """Return True iff a pending cancel-action targets this video_id;
    consume the action when matched. Side-effect-only; no exceptions.

    Non-matching cancel actions (different video_id) and non-cancel actions
    are left in place for other consumers.
    """
    for path in list_pending():
        try:
            data = read_action(path)
        except Exception:
            logger.exception(f"failed to read action file {path}")
            continue
        if data.get("action_type") != "cancel":
            continue
        if data.get("payload", {}).get("video_id") != video_id:
            continue
        mark_consumed(path, result="cancelled")
        return True
    return False


def mark_consumed(path: Path, result: str, error: Optional[str] = None) -> Path:
    """Move the file to actions/consumed/ with result metadata appended."""
    ensure_studio_dirs()
    data = read_action(path)
    data["consumed_at_ms"] = int(time.time() * 1000)
    data["result"] = result
    if error:
        data["error"] = error
    dest = ACTIONS_CONSUMED_DIR / path.name
    tmp = ACTIONS_CONSUMED_DIR / f".{path.name}.tmp"
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, dest)
    path.unlink()
    return dest
