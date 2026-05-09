"""High-level recorder API used by the pipeline. One instance per pipeline run.

Writes pipeline state transitions to the studio SQLite index.
All methods are idempotency-friendly: calling twice does not corrupt state.
"""
from __future__ import annotations

import logging
import sqlite3
import time
from pathlib import Path
from typing import Callable, Optional

from src.studio import db
from src.studio.repos import (
    ActionRepo,
    CostRecord,
    CostRepo,
    GateRepo,
    RunRecord,
    RunRepo,
    StageRecord,
    StageRepo,
)

logger = logging.getLogger(__name__)


def _now() -> int:
    return int(time.time())


class StateRecorder:
    def __init__(self, db_path: Path):
        self._db_path = db_path
        self._conn = db.connect(db_path)
        self.runs = RunRepo(self._conn)
        self.stages = StageRepo(self._conn)
        self.costs = CostRepo(self._conn)
        self.gates = GateRepo(self._conn)
        self.actions = ActionRepo(self._conn)
        # Per-video metadata kept in memory so we can re-create a missing
        # `runs` row if a downstream FK upsert fails (e.g. after a state.db
        # swap or a race with another writer).
        self._run_meta: dict[str, dict] = {}

    def _heal_and_retry(
        self, op: Callable[[], None], video_id: str,
    ) -> None:
        """Run `op`. If it fails with a FOREIGN KEY constraint error and
        we have cached metadata for this `video_id`, re-insert the runs
        row and retry once. Any other error (or healing failure) is
        re-raised so the caller can see it.
        """
        try:
            op()
        except sqlite3.IntegrityError as exc:
            if "FOREIGN KEY" not in str(exc):
                raise
            meta = self._run_meta.get(video_id)
            if meta is None:
                raise
            logger.warning(
                "Recorder FK violation for %s — re-creating runs row from "
                "cached metadata and retrying", video_id,
            )
            try:
                self.runs.insert(RunRecord(**meta))
            except sqlite3.IntegrityError:
                # Row already exists — fine, just retry the op.
                pass
            op()

    def _heal_silent_noop(
        self, op: Callable[[], int], video_id: str,
    ) -> None:
        """Run `op()` (returns rowcount). If `rowcount == 0`, attempt to
        re-insert the runs row from cache and retry once. Useful for
        UPDATEs that would otherwise silently no-op when the parent row
        was deleted out from under us — SQLite's UPDATE-with-no-match is
        silent (no FK error) so `_heal_and_retry` doesn't catch this.
        """
        rowcount = op()
        if rowcount > 0:
            return
        meta = self._run_meta.get(video_id)
        if meta is None:
            # Nothing to heal with — let the no-op stand.
            return
        logger.warning(
            "Recorder UPDATE no-op for %s — re-creating runs row from "
            "cached metadata and retrying", video_id,
        )
        try:
            self.runs.insert(RunRecord(**meta))
        except sqlite3.IntegrityError:
            # Row appeared between op() and insert — fine, just retry.
            pass
        if op() == 0:
            # Pathological: row exists post-insert but UPDATE still no-ops.
            # Surface loudly so we don't silently swallow data loss.
            logger.error(
                "Recorder UPDATE still no-op for %s after re-insert — "
                "possible video_id mismatch or concurrent delete",
                video_id,
            )

    # TODO(self-heal): gate_blocked / gate_unblocked (update_gate) and the
    # `UPDATE runs SET total_cost_usd` inside CostRepo.record are also
    # silent-noop-prone on a missing parent row. Wrap them with
    # _heal_silent_noop next time we touch the recorder.

    # ---- Run lifecycle ---------------------------------------------------

    def run_started(
        self, video_id: str, channel: str, topic: str, output_dir: str,
    ) -> None:
        now = _now()
        meta = dict(
            video_id=video_id, channel=channel, topic=topic,
            status="running", created_at=now, started_at=now,
            output_dir=output_dir, heartbeat_at=now,
        )
        # Cache for self-healing FK violations.
        self._run_meta[video_id] = meta
        self.runs.insert(RunRecord(**meta))

    def run_completed(
        self, video_id: str, youtube_video_id: str | None = None,
    ) -> None:
        now = _now()
        self._heal_silent_noop(
            lambda: self.runs.update_status(
                video_id, status="completed", finished_at=now,
            ),
            video_id,
        )
        if youtube_video_id:
            self._heal_silent_noop(
                lambda: self._conn.execute(
                    "UPDATE runs SET youtube_video_id = ? WHERE video_id = ?",
                    (youtube_video_id, video_id),
                ).rowcount,
                video_id,
            )

    def run_cancelled(self, video_id: str, reason: str = "cancelled") -> None:
        self._heal_silent_noop(
            lambda: self.runs.update_status(
                video_id, status="cancelled",
                failure_reason=reason, finished_at=_now(),
            ),
            video_id,
        )

    # ---- Stages ----------------------------------------------------------

    def stage_started(self, video_id: str, name: str) -> None:
        self._heal_and_retry(
            lambda: self.stages.upsert(StageRecord(
                video_id=video_id, name=name, status="running",
                started_at=_now(), progress=0.0,
            )),
            video_id,
        )

    def stage_progress(
        self, video_id: str, name: str, progress: float,
        message: str | None = None,
    ) -> None:
        self.stages.update_progress(video_id, name, progress, message)

    def stage_completed(self, video_id: str, name: str) -> None:
        self._heal_and_retry(
            lambda: self.stages.upsert(StageRecord(
                video_id=video_id, name=name, status="completed",
                finished_at=_now(), progress=1.0,
            )),
            video_id,
        )

    def stage_failed(self, video_id: str, name: str, reason: str) -> None:
        self._heal_and_retry(
            lambda: self.stages.upsert(StageRecord(
                video_id=video_id, name=name, status="failed",
                finished_at=_now(),
            )),
            video_id,
        )
        self._heal_silent_noop(
            lambda: self.runs.update_status(
                video_id, status="failed",
                failed_stage=name, failure_reason=reason,
                finished_at=_now(),
            ),
            video_id,
        )

    # ---- Costs -----------------------------------------------------------

    def record_cost(
        self, video_id: str, stage: str, provider: str,
        units: float, unit_type: str, cost_usd: float,
    ) -> None:
        self.costs.record(CostRecord(
            video_id=video_id, stage=stage, provider=provider,
            units=units, unit_type=unit_type, cost_usd=cost_usd,
            occurred_at=_now(),
        ))

    # ---- Gates -----------------------------------------------------------

    def gate_blocked(self, video_id: str, gate: str) -> None:
        self.runs.update_gate(video_id, gate)
        self.runs.update_status(video_id, status="paused")

    def gate_unblocked(self, video_id: str) -> None:
        self.runs.update_gate(video_id, None)
        self.runs.update_status(video_id, status="running")

    def gate_decided(
        self, video_id: str, gate: str, decision: str, notes: str | None,
    ) -> None:
        self.gates.record(video_id, gate, decision, notes, _now())

    def peek_gate_decision(self, video_id: str, gate: str) -> Optional[dict]:
        return self.gates.peek_latest(video_id, gate)

    # ---- Heartbeat -------------------------------------------------------

    def heartbeat(self, video_id: str) -> None:
        self._heal_silent_noop(
            lambda: self.runs.update_heartbeat(video_id, _now()),
            video_id,
        )

    # ---- Reads (used by UI + tests) --------------------------------------

    def get_run(self, video_id: str) -> Optional[RunRecord]:
        rec = self.runs.get(video_id)
        if rec is not None and video_id not in self._run_meta:
            # Cache so a later FK self-heal can re-insert the row.
            from dataclasses import asdict
            self._run_meta[video_id] = asdict(rec)
        return rec

    def list_stages(self, video_id: str) -> list[StageRecord]:
        return self.stages.list(video_id)

    def close(self) -> None:
        self._conn.close()
