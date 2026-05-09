"""Repository classes wrapping SQL for the studio state DB."""
from __future__ import annotations

import re
import sqlite3
from dataclasses import asdict, dataclass, field
from typing import Optional


_MONTH_RE = re.compile(r"^\d{4}-\d{2}$")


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
    ) -> int:
        cur = self._conn.execute(
            """
            UPDATE runs SET status = ?,
                            failed_stage = COALESCE(?, failed_stage),
                            failure_reason = COALESCE(?, failure_reason),
                            finished_at = COALESCE(?, finished_at)
            WHERE video_id = ?
            """,
            (status, failed_stage, failure_reason, finished_at, video_id),
        )
        return cur.rowcount

    def update_heartbeat(self, video_id: str, timestamp: int) -> int:
        cur = self._conn.execute(
            "UPDATE runs SET heartbeat_at = ? WHERE video_id = ?",
            (timestamp, video_id),
        )
        return cur.rowcount

    def update_gate(self, video_id: str, gate: Optional[str]) -> None:
        self._conn.execute(
            "UPDATE runs SET gate_blocked_on = ? WHERE video_id = ?",
            (gate, video_id),
        )


# ---- Stages -------------------------------------------------------------

@dataclass
class StageRecord:
    video_id: str
    name: str
    status: str
    started_at: Optional[int] = None
    finished_at: Optional[int] = None
    progress: float = 0.0
    message: Optional[str] = None


class StageRepo:
    # Insertion order preserved via SQLite ROWID ordering in list(), which
    # is sufficient for our fixed pipeline stage list.
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def upsert(self, rec: StageRecord) -> None:
        self._conn.execute(
            """
            INSERT INTO stages (video_id, name, status, started_at,
                                finished_at, progress, message)
            VALUES (:video_id, :name, :status, :started_at,
                    :finished_at, :progress, :message)
            ON CONFLICT(video_id, name) DO UPDATE SET
                status      = excluded.status,
                started_at  = COALESCE(excluded.started_at, stages.started_at),
                finished_at = COALESCE(excluded.finished_at, stages.finished_at),
                progress    = excluded.progress,
                message     = excluded.message
            """,
            asdict(rec),
        )

    def list(self, video_id: str) -> list[StageRecord]:
        rows = self._conn.execute(
            "SELECT * FROM stages WHERE video_id = ? ORDER BY rowid", (video_id,)
        ).fetchall()
        return [StageRecord(**dict(r)) for r in rows]

    def update_progress(
        self, video_id: str, name: str, progress: float, message: str | None = None
    ) -> None:
        self._conn.execute(
            "UPDATE stages SET progress = ?, message = ? WHERE video_id = ? AND name = ?",
            (progress, message, video_id, name),
        )


# ---- Costs --------------------------------------------------------------

@dataclass
class CostRecord:
    video_id: str
    stage: str
    provider: str
    units: float
    unit_type: str
    cost_usd: float
    occurred_at: int


class CostRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def record(self, rec: CostRecord) -> None:
        self._conn.execute("BEGIN")
        try:
            self._conn.execute(
                """
                INSERT INTO costs (video_id, stage, provider, units, unit_type,
                                    cost_usd, occurred_at)
                VALUES (:video_id, :stage, :provider, :units, :unit_type,
                        :cost_usd, :occurred_at)
                """,
                asdict(rec),
            )
            # keep runs.total_cost_usd in sync
            self._conn.execute(
                "UPDATE runs SET total_cost_usd = total_cost_usd + ? WHERE video_id = ?",
                (rec.cost_usd, rec.video_id),
            )
            self._conn.execute("COMMIT")
        except Exception:
            self._conn.execute("ROLLBACK")
            raise

    def sum_for_run(self, video_id: str) -> float:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0.0) FROM costs WHERE video_id = ?",
            (video_id,),
        ).fetchone()
        return float(row[0])

    def sum_by_channel_month(self, month: str) -> list[dict]:
        """`month` format: 'YYYY-MM'."""
        if not _MONTH_RE.match(month):
            raise ValueError(f"month must be 'YYYY-MM', got {month!r}")
        rows = self._conn.execute(
            """
            SELECT r.channel AS channel,
                   SUM(c.cost_usd) AS total_usd,
                   COUNT(DISTINCT c.video_id) AS runs
            FROM costs c
            JOIN runs r ON r.video_id = c.video_id
            WHERE strftime('%Y-%m', c.occurred_at, 'unixepoch') = ?
            GROUP BY r.channel
            ORDER BY total_usd DESC
            """,
            (month,),
        ).fetchall()
        return [dict(r) for r in rows]

    def sum_for_today(self) -> float:
        """Sum of all costs recorded since UTC midnight today.

        Reads the costs ledger directly (not the calendar), so in-flight
        spend on a still-running video is included — important for the
        cost kill switch, which must brake before a runaway video finishes.
        """
        row = self._conn.execute(
            """
            SELECT COALESCE(SUM(cost_usd), 0.0)
            FROM costs
            WHERE strftime('%Y-%m-%d', occurred_at, 'unixepoch') = date('now')
            """
        ).fetchone()
        return float(row[0])


# ---- Gates --------------------------------------------------------------

class GateRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def record(
        self, video_id: str, gate: str, decision: str,
        notes: Optional[str], decided_at: int,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO gate_decisions (video_id, gate, decision, notes, decided_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (video_id, gate, decision, notes, decided_at),
        )

    def peek_latest(self, video_id: str, gate: str) -> Optional[dict]:
        row = self._conn.execute(
            """
            SELECT decision, notes, decided_at FROM gate_decisions
            WHERE video_id = ? AND gate = ?
            ORDER BY decided_at DESC LIMIT 1
            """,
            (video_id, gate),
        ).fetchone()
        return dict(row) if row else None


# ---- Actions ------------------------------------------------------------

import json as _json


class ActionRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def insert(self, action_type: str, payload: dict, created_at: int) -> int:
        cur = self._conn.execute(
            """
            INSERT INTO actions (action_type, payload_json, created_at)
            VALUES (?, ?, ?)
            """,
            (action_type, _json.dumps(payload), created_at),
        )
        return int(cur.lastrowid)

    def list_pending(self) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM actions WHERE consumed_at IS NULL ORDER BY id"
        ).fetchall()
        out: list[dict] = []
        for r in rows:
            d = dict(r)
            d["payload"] = _json.loads(d.pop("payload_json"))
            out.append(d)
        return out

    def mark_consumed(
        self, action_id: int, result: str,
        error: Optional[str], consumed_at: int,
    ) -> None:
        self._conn.execute(
            """
            UPDATE actions SET consumed_at = ?, result = ?, error = ?
            WHERE id = ?
            """,
            (consumed_at, result, error, action_id),
        )


# ---- YouTube metrics ----------------------------------------------------

@dataclass
class YtDaily:
    youtube_video_id: str
    date: str
    views: Optional[int] = None
    watch_time_min: Optional[float] = None
    avg_view_duration: Optional[float] = None
    impressions: Optional[int] = None
    ctr: Optional[float] = None
    subs_gained: Optional[int] = None


class YoutubeMetricsRepo:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def upsert(self, rec: YtDaily) -> None:
        self._conn.execute(
            """
            INSERT INTO yt_metrics_daily
                (youtube_video_id, date, views, watch_time_min,
                 avg_view_duration, impressions, ctr, subs_gained)
            VALUES (:youtube_video_id, :date, :views, :watch_time_min,
                    :avg_view_duration, :impressions, :ctr, :subs_gained)
            ON CONFLICT(youtube_video_id, date) DO UPDATE SET
                views             = COALESCE(excluded.views, yt_metrics_daily.views),
                watch_time_min    = COALESCE(excluded.watch_time_min, yt_metrics_daily.watch_time_min),
                avg_view_duration = COALESCE(excluded.avg_view_duration, yt_metrics_daily.avg_view_duration),
                impressions       = COALESCE(excluded.impressions, yt_metrics_daily.impressions),
                ctr               = COALESCE(excluded.ctr, yt_metrics_daily.ctr),
                subs_gained       = COALESCE(excluded.subs_gained, yt_metrics_daily.subs_gained)
            """,
            asdict(rec),
        )

    def for_video(self, youtube_video_id: str) -> list[YtDaily]:
        rows = self._conn.execute(
            "SELECT * FROM yt_metrics_daily WHERE youtube_video_id = ? ORDER BY date",
            (youtube_video_id,),
        ).fetchall()
        return [YtDaily(**dict(r)) for r in rows]
