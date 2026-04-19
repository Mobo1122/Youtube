"""FastAPI app for the Midnight Control UI."""
from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from pathlib import Path as _P

import yaml
from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from src.studio import db
from src.studio._paths import DB_PATH, PROJECT_ROOT, ensure_studio_dirs
from src.studio.repos import RunRepo, StageRepo
from src.ui_api.deps import get_conn
from src.ui_api.schemas import CostLine, RunDetail, RunSummary, StageInfo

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


@app.get("/api/channels")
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
        failed_stage=r.failed_stage, gate_blocked_on=r.gate_blocked_on,
        total_cost_usd=r.total_cost_usd, youtube_video_id=r.youtube_video_id,
    )


# Artifacts we care about for the UI — keep ordered for display.
_ARTIFACT_GLOBS = (
    "script.json",
    "metadata.json",
    "audio/narration.mp3",
    "audio/narration.srt",
    "audio/music.mp3",
    "video/final.mp4",
    "video/final_shorts.mp4",
    "thumbnails/*.png",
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
