"""Fire-and-forget cost sink for pipeline stages.

Provides a module-level record_cost() that writes to the studio state DB
without requiring the caller to own a StateRecorder.
"""
from __future__ import annotations

import logging
import time as _t
from typing import Optional

from src.studio import db
from src.studio._paths import DB_PATH
from src.studio.repos import CostRecord, CostRepo

logger = logging.getLogger(__name__)


def record_cost(
    video_id: Optional[str],
    stage: str,
    provider: str,
    units: float,
    unit_type: str,
    cost_usd: float,
) -> None:
    """Write a cost ledger entry. video_id may be None in edge cases; silently no-op."""
    if not video_id:
        return
    try:
        conn = db.connect(DB_PATH)
        try:
            CostRepo(conn).record(CostRecord(
                video_id=video_id, stage=stage, provider=provider,
                units=units, unit_type=unit_type, cost_usd=cost_usd,
                occurred_at=int(_t.time()),
            ))
        finally:
            conn.close()
    except Exception:
        logger.exception("cost_sink.record_cost failed")
