"""Repository classes wrapping SQL for the studio state DB."""
from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Optional


# ---- Runs ---------------------------------------------------------------

@dataclass
class RunRecord:
    video_id: str
    channel: str
    topic: str
    status: str
    created_at: int
    output_dir: str
    started_at: Optional[int] = None
    finished_at: Optional[int] = None
    heartbeat_at: Optional[int] = None
    failed_stage: Optional[str] = None
    failure_reason: Optional[str] = None
    gate_blocked_on: Optional[str] = None
    youtube_video_id: Optional[str] = None
    total_cost_usd: float = 0.0


# Note: all repos assume the connection is opened via src.studio.db.connect()
# which uses isolation_level=None (SQLite autocommit). Writes persist immediately.
class RunRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def insert(self, rec: RunRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO runs (
                video_id, channel, topic, status, created_at, started_at,
                finished_at, heartbeat_at, failed_stage, failure_reason,
                gate_blocked_on, output_dir, youtube_video_id, total_cost_usd
            ) VALUES (
                :video_id, :channel, :topic, :status, :created_at, :started_at,
                :finished_at, :heartbeat_at, :failed_stage, :failure_reason,
                :gate_blocked_on, :output_dir, :youtube_video_id, :total_cost_usd
            )
            """,
            asdict(rec),
        )

    def get(self, video_id: str) -> Optional[RunRecord]:
        row = self._conn.execute(
            "SELECT * FROM runs WHERE video_id = ?", (video_id,)
        ).fetchone()
        return RunRecord(**dict(row)) if row else None

    def list(
        self,
        channel: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 200,
    ) -> list[RunRecord]:
        sql = "SELECT * FROM runs WHERE 1=1"
        params: list = []
        if channel is not None:
            sql += " AND channel = ?"
            params.append(channel)
        if status is not None:
            sql += " AND status = ?"
            params.append(status)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(limit)
        return [RunRecord(**dict(r)) for r in self._conn.execute(sql, params)]

    def update_status(
        self,
        video_id: str,
        status: str,
        failed_stage: Optional[str] = None,
        failure_reason: Optional[str] = None,
        finished_at: Optional[int] = None,
    ) -> None:
        self._conn.execute(
            """
            UPDATE runs SET status = ?,
                            failed_stage = COALESCE(?, failed_stage),
                            failure_reason = COALESCE(?, failure_reason),
                            finished_at = COALESCE(?, finished_at)
            WHERE video_id = ?
            """,
            (status, failed_stage, failure_reason, finished_at, video_id),
        )

    def update_heartbeat(self, video_id: str, timestamp: int) -> None:
        self._conn.execute(
            "UPDATE runs SET heartbeat_at = ? WHERE video_id = ?",
            (timestamp, video_id),
        )

    def update_gate(self, video_id: str, gate: Optional[str]) -> None:
        self._conn.execute(
            "UPDATE runs SET gate_blocked_on = ? WHERE video_id = ?",
            (gate, video_id),
        )
