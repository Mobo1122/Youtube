"""FastAPI app for the Midnight Control UI."""
from __future__ import annotations

import asyncio as _asyncio
import sqlite3
import time as _time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from pathlib import Path as _P

import yaml
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from sse_starlette.sse import EventSourceResponse

from src.studio import actions as _studio_actions
from src.studio import calendar_reader as _calendar_reader
from src.studio import db
from src.studio._paths import DB_PATH, LOGS_DIR as _LOGS_DIR, PROJECT_ROOT, ensure_studio_dirs
from src.studio.repos import ActionRepo, CostRepo, GateRepo, RunRepo, StageRepo
from src.ui_api.deps import get_conn
from src.ui_api.schemas import (
    ActionAccepted,
    AwaitingGate,
    CalendarEntryResp,
    ChannelCard,
    ChannelInfo,
    CostLine,
    CostSummary,
    CostSummaryRow,
    Dashboard,
    GateDecisionRequest,
    MonthRollup,
    RunDetail,
    RunSummary,
    StageInfo,
    TriggerRunRequest,
    VideoMetricsRow,
)

CHANNELS_DIR: Path = PROJECT_ROOT / "channels"


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_studio_dirs()
    db.migrate(DB_PATH)
    yield


app = FastAPI(title="Midnight Control API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        # Tailnet origins can be added in Phase 6 when deploying
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@app.get("/api/channels", response_model=list[ChannelInfo])
def list_channels() -> list[dict]:
    out: list[dict] = []
    if not CHANNELS_DIR.is_dir():
        return out
    for yaml_path in sorted(CHANNELS_DIR.glob("*.yaml")):
        if yaml_path.stem == "example":
            continue
        data = yaml.safe_load(yaml_path.read_text()) or {}
        out.append({
            "name": data.get("name", yaml_path.stem),
            "display_name": data.get("display_name", yaml_path.stem),
            "video_length_minutes": data.get("video_length_minutes"),
        })
    return out


def _run_to_summary(r) -> RunSummary:
    return RunSummary(
        video_id=r.video_id, channel=r.channel, topic=r.topic,
        status=r.status, created_at=r.created_at, finished_at=r.finished_at,
        failed_stage=r.failed_stage, failure_reason=r.failure_reason,
        gate_blocked_on=r.gate_blocked_on,
        total_cost_usd=r.total_cost_usd, youtube_video_id=r.youtube_video_id,
    )


# Artifacts we care about for the UI — keep ordered for display.
# Names must match what the pipeline writes (video_assembler / audio_producer /
# thumbnail_generator); intermediates like concat.mp4 and clips/ are left out.
_ARTIFACT_GLOBS = (
    "video/assembled.mp4",
    "video/shorts.mp4",
    "thumbnails/*.jpg",
    "thumbnails/*.png",
    "script.json",
    "metadata.json",
    "audio/narration.mp3",
    "audio/subtitles.srt",
    "audio/music.mp3",
)

_MAX_ARTIFACTS = 50


def _list_artifacts(output_dir: str) -> list[str]:
    p = _P(output_dir)
    if not p.is_dir():
        return []
    out: list[str] = []
    for pattern in _ARTIFACT_GLOBS:
        for match in sorted(p.glob(pattern)):
            if match.is_file():
                out.append(str(match.relative_to(p)))
                if len(out) >= _MAX_ARTIFACTS:
                    return out
    return out


@app.get("/api/runs", response_model=list[RunSummary])
def list_runs(
    channel: str | None = None,
    status: str | None = None,
    limit: int = 200,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[RunSummary]:
    rows = RunRepo(conn).list(channel=channel, status=status, limit=limit)
    return [_run_to_summary(r) for r in rows]


@app.get("/api/runs/{video_id}", response_model=RunDetail)
def run_detail(
    video_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
) -> RunDetail:
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    stages = StageRepo(conn).list(video_id)
    cost_rows = conn.execute(
        "SELECT provider, stage, cost_usd, occurred_at FROM costs WHERE video_id = ? ORDER BY id",
        (video_id,),
    ).fetchall()
    return RunDetail(
        **_run_to_summary(run).model_dump(),
        stages=[StageInfo(
            name=s.name, status=s.status,
            started_at=s.started_at, finished_at=s.finished_at,
            progress=s.progress, message=s.message,
        ) for s in stages],
        costs=[CostLine(**dict(c)) for c in cost_rows],
        artifacts=_list_artifacts(run.output_dir),
    )


def _log_path_for(run) -> _P:
    return _LOGS_DIR / run.channel / f"{run.video_id}.log"


@app.get("/api/runs/{video_id}/logs")
def get_logs(
    video_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict:
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    log_path = _log_path_for(run)
    return {
        "video_id": video_id,
        "lines": log_path.read_text().splitlines() if log_path.exists() else [],
    }


@app.get("/api/runs/{video_id}/logs/stream")
async def stream_logs(
    video_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    log_path = _log_path_for(run)

    async def event_gen():
        # Replay the last 500 lines so the UI has context immediately
        if log_path.exists():
            tail = log_path.read_text().splitlines()[-500:]
            for line in tail:
                yield {"data": line}
        position = log_path.stat().st_size if log_path.exists() else 0
        while True:
            if log_path.exists() and log_path.stat().st_size > position:
                with log_path.open() as f:
                    f.seek(position)
                    for line in f:
                        yield {"data": line.rstrip("\n")}
                    position = f.tell()
            await _asyncio.sleep(0.5)

    return EventSourceResponse(event_gen())


@app.get("/api/runs/{video_id}/artifacts/{path:path}")
def get_artifact(
    video_id: str, path: str,
    conn: sqlite3.Connection = Depends(get_conn),
):
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    base = _P(run.output_dir).resolve()
    target = (base / path).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise HTTPException(400, "invalid path")
    if not target.is_file():
        raise HTTPException(404, "artifact not found")
    return FileResponse(target)


_VALID_GATES = {"script_approval", "thumbnail_approval"}


@app.post("/api/runs", response_model=ActionAccepted, status_code=202)
def trigger_run(
    req: TriggerRunRequest,
    conn: sqlite3.Connection = Depends(get_conn),
) -> ActionAccepted:
    # Enforce per-channel lock: reject if there's an active (running|paused|queued) run
    existing = conn.execute(
        """SELECT video_id FROM runs
           WHERE channel = ? AND status IN ('running', 'paused', 'queued')
           LIMIT 1""",
        (req.channel,),
    ).fetchone()
    if existing:
        raise HTTPException(409, f"channel busy: active run {existing['video_id']}")

    aid = ActionRepo(conn).insert(
        "trigger_run",
        {"channel": req.channel, "topic": req.topic},
        int(_time.time()),
    )
    _studio_actions.write_action(
        "trigger_run", {"channel": req.channel, "topic": req.topic}
    )
    return ActionAccepted(action_id=aid)


@app.post("/api/runs/{video_id}/cancel", response_model=ActionAccepted, status_code=202)
def cancel_run(
    video_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
) -> ActionAccepted:
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    if run.status in {"completed", "failed", "cancelled"}:
        raise HTTPException(409, f"run is already {run.status}")

    aid = ActionRepo(conn).insert(
        "cancel", {"video_id": video_id}, int(_time.time())
    )
    _studio_actions.write_action("cancel", {"video_id": video_id})
    return ActionAccepted(action_id=aid)


@app.post("/api/runs/{video_id}/retry", response_model=ActionAccepted, status_code=202)
def retry_run(
    video_id: str,
    conn: sqlite3.Connection = Depends(get_conn),
) -> ActionAccepted:
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    if run.status != "failed":
        raise HTTPException(409, f"can only retry failed runs; status is {run.status}")

    aid = ActionRepo(conn).insert(
        "retry_stage",
        {"video_id": video_id, "channel": run.channel, "topic": run.topic},
        int(_time.time()),
    )
    _studio_actions.write_action(
        "retry_stage",
        {"video_id": video_id, "channel": run.channel, "topic": run.topic},
    )
    return ActionAccepted(action_id=aid)


@app.post(
    "/api/runs/{video_id}/gates/{gate}",
    response_model=ActionAccepted,
    status_code=202,
)
def gate_decision(
    video_id: str,
    gate: str,
    req: GateDecisionRequest,
    conn: sqlite3.Connection = Depends(get_conn),
) -> ActionAccepted:
    if gate not in _VALID_GATES:
        raise HTTPException(400, f"unknown gate: {gate}")
    run = RunRepo(conn).get(video_id)
    if run is None:
        raise HTTPException(404, "run not found")
    if run.gate_blocked_on != gate:
        raise HTTPException(
            409,
            f"run is not blocked on {gate} (blocked_on={run.gate_blocked_on!r})",
        )

    # Record decision directly in DB (pipeline polls it)
    GateRepo(conn).record(video_id, gate, req.decision, req.notes, int(_time.time()))
    aid = ActionRepo(conn).insert(
        f"{req.decision}_gate",
        {"video_id": video_id, "gate": gate, "notes": req.notes},
        int(_time.time()),
    )
    return ActionAccepted(action_id=aid)


@app.get("/api/gates/pending", response_model=list[RunSummary])
def pending_gates(conn: sqlite3.Connection = Depends(get_conn)) -> list[RunSummary]:
    rows = RunRepo(conn).list(status="paused")
    return [_run_to_summary(r) for r in rows if r.gate_blocked_on]


@app.get("/api/costs/summary", response_model=CostSummary)
def costs_summary(
    month: str | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> CostSummary:
    if month is None:
        month = datetime.now(timezone.utc).strftime("%Y-%m")

    rows = CostRepo(conn).sum_by_channel_month(month)
    total = sum(r["total_usd"] or 0 for r in rows)

    # Provider breakdown for the same month
    provider_rows = conn.execute(
        """
        SELECT provider, SUM(cost_usd) AS amt
        FROM costs
        WHERE strftime('%Y-%m', occurred_at, 'unixepoch') = ?
        GROUP BY provider
        ORDER BY amt DESC
        """,
        (month,),
    ).fetchall()
    by_provider = {r["provider"]: float(r["amt"] or 0) for r in provider_rows}

    return CostSummary(
        month=month,
        rows=[CostSummaryRow(**r) for r in rows],
        total_usd=total,
        by_provider=by_provider,
    )


@app.get("/api/dashboard", response_model=Dashboard)
def dashboard(conn: sqlite3.Connection = Depends(get_conn)) -> Dashboard:
    # Month rollup
    now = datetime.now(timezone.utc)
    month = now.strftime("%Y-%m")
    m_row = conn.execute(
        """
        SELECT
            COUNT(*) FILTER (WHERE status = 'completed') AS runs_completed,
            COUNT(*) FILTER (WHERE youtube_video_id IS NOT NULL) AS videos_published,
            COALESCE(SUM(total_cost_usd), 0.0) AS total_cost_usd
        FROM runs
        WHERE strftime('%Y-%m', created_at, 'unixepoch') = ?
        """,
        (month,),
    ).fetchone()
    rollup = MonthRollup(
        month=month,
        runs_completed=m_row["runs_completed"],
        total_cost_usd=float(m_row["total_cost_usd"]),
        videos_published=m_row["videos_published"],
    )

    # Per-channel cards
    cards: list[ChannelCard] = []
    for ch in list_channels():
        # Current run = most-recent non-terminal run on this channel
        current_row = conn.execute(
            """
            SELECT * FROM runs
            WHERE channel = ? AND status IN ('running', 'paused', 'queued')
            ORDER BY created_at DESC LIMIT 1
            """,
            (ch["name"],),
        ).fetchone()
        current = _run_to_summary(RunRepo(conn).get(current_row["video_id"])) if current_row else None

        awaiting = None
        if current_row and current_row["gate_blocked_on"]:
            awaiting = AwaitingGate(
                video_id=current_row["video_id"],
                gate=current_row["gate_blocked_on"],
                topic=current_row["topic"],
            )

        cards.append(ChannelCard(
            name=ch["name"],
            display_name=ch["display_name"],
            current_run=current,
            awaiting_gate=awaiting,
        ))

    return Dashboard(month_rollup=rollup, channels=cards)


@app.get("/api/calendar", response_model=list[CalendarEntryResp])
def get_calendar(
    from_: str | None = Query(None, alias="from"),
    to: str | None = None,
) -> list[dict]:
    """Read-only calendar view. Returns entries scheduled between two ISO-8601
    timestamps (inclusive). When neither is provided, returns all entries.
    """
    entries = _calendar_reader.entries_between(from_, to)
    return [e.model_dump() for e in entries]


@app.get("/api/metrics/youtube", response_model=list[VideoMetricsRow])
def youtube_metrics(
    channel: str | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[VideoMetricsRow]:
    """Per-video rollup across all tracked days. Sorted by total views desc."""
    params: list = []
    sql = """
        SELECT
            r.youtube_video_id       AS youtube_video_id,
            r.channel                AS channel,
            r.topic                  AS topic,
            r.video_id               AS video_id,
            COALESCE(SUM(m.views), 0)          AS total_views,
            COALESCE(SUM(m.watch_time_min), 0) AS total_watch_time_min,
            AVG(m.ctr)                         AS avg_ctr,
            COUNT(m.date)                      AS days_tracked
        FROM runs r
        LEFT JOIN yt_metrics_daily m ON m.youtube_video_id = r.youtube_video_id
        WHERE r.youtube_video_id IS NOT NULL
    """
    if channel:
        sql += " AND r.channel = ?"
        params.append(channel)
    sql += " GROUP BY r.youtube_video_id ORDER BY total_views DESC"

    rows = conn.execute(sql, params).fetchall()
    return [VideoMetricsRow(**dict(r)) for r in rows]
