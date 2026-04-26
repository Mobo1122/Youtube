"""High-level recorder API used by the pipeline. One instance per pipeline run.

Writes pipeline state transitions to the studio SQLite index.
All methods are idempotency-friendly: calling twice does not corrupt state.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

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

    # ---- Run lifecycle ---------------------------------------------------

    def run_started(
        self, video_id: str, channel: str, topic: str, output_dir: str,
    ) -> None:
        now = _now()
        self.runs.insert(RunRecord(
            video_id=video_id, channel=channel, topic=topic,
            status="running", created_at=now, started_at=now,
            output_dir=output_dir, heartbeat_at=now,
        ))

    def run_completed(
        self, video_id: str, youtube_video_id: str | None = None,
    ) -> None:
        now = _now()
        self.runs.update_status(video_id, status="completed", finished_at=now)
        if youtube_video_id:
            self._conn.execute(
                "UPDATE runs SET youtube_video_id = ? WHERE video_id = ?",
                (youtube_video_id, video_id),
            )

    def run_cancelled(self, video_id: str, reason: str = "cancelled") -> None:
        self.runs.update_status(
            video_id, status="cancelled",
            failure_reason=reason, finished_at=_now(),
        )

    # ---- Stages ----------------------------------------------------------

    def stage_started(self, video_id: str, name: str) -> None:
        self.stages.upsert(StageRecord(
            video_id=video_id, name=name, status="running",
            started_at=_now(), progress=0.0,
        ))

    def stage_progress(
        self, video_id: str, name: str, progress: float,
        message: str | None = None,
    ) -> None:
        self.stages.update_progress(video_id, name, progress, message)

    def stage_completed(self, video_id: str, name: str) -> None:
        self.stages.upsert(StageRecord(
            video_id=video_id, name=name, status="completed",
            finished_at=_now(), progress=1.0,
        ))

    def stage_failed(self, video_id: str, name: str, reason: str) -> None:
        self.stages.upsert(StageRecord(
            video_id=video_id, name=name, status="failed",
            finished_at=_now(),
        ))
        self.runs.update_status(
            video_id, status="failed",
            failed_stage=name, failure_reason=reason,
            finished_at=_now(),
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
        self.runs.update_heartbeat(video_id, _now())

    # ---- Reads (used by UI + tests) --------------------------------------

    def get_run(self, video_id: str) -> Optional[RunRecord]:
        return self.runs.get(video_id)

    def list_stages(self, video_id: str) -> list[StageRecord]:
        return self.stages.list(video_id)

    def close(self) -> None:
        self._conn.close()
