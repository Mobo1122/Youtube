"""Populate the studio state DB from existing output/{channel}/{video_id}/metadata.json files.

One-off utility — safe to run multiple times (idempotent via video_id PK check).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from src.studio import db as studio_db
from src.studio._paths import DB_PATH, PROJECT_ROOT
from src.studio.recorder import StateRecorder
from src.studio.repos import RunRecord, StageRecord


def _derive_status(stages: dict[str, str]) -> tuple[str, Optional[str]]:
    """Figure out the run's overall status from its stage statuses.

    Returns (status, failed_stage) where failed_stage is None unless status='failed'.
    """
    if any(v == "failed" for v in stages.values()):
        failed_stage = next(k for k, v in stages.items() if v == "failed")
        return "failed", failed_stage
    if stages and all(v == "completed" for v in stages.values()):
        return "completed", None
    return "incomplete", None


def backfill_from_output(output_dir: Path, db_path: Path) -> dict:
    """Scan output dirs and insert runs/stages into DB. Returns counts."""
    runs_inserted = 0
    stages_inserted = 0
    rec = StateRecorder(db_path)
    try:
        if not output_dir.is_dir():
            return {"runs_inserted": 0, "stages_inserted": 0}
        for channel_dir in sorted(output_dir.iterdir()):
            if not channel_dir.is_dir():
                continue
            channel = channel_dir.name
            for vid_dir in sorted(channel_dir.iterdir()):
                meta = vid_dir / "metadata.json"
                if not meta.is_file():
                    continue
                data = json.loads(meta.read_text())
                video_id = data.get("video_id") or vid_dir.name
                if rec.get_run(video_id) is not None:
                    continue  # idempotent

                stages = data.get("stages", {})
                status, failed_stage = _derive_status(stages)
                created_at = int(meta.stat().st_mtime)

                rec.runs.insert(RunRecord(
                    video_id=video_id,
                    channel=channel,
                    topic=data.get("topic", ""),
                    status=status,
                    created_at=created_at,
                    output_dir=str(vid_dir),
                    failed_stage=failed_stage,
                    total_cost_usd=float(data.get("total_cost_usd", 0.0)),
                ))
                runs_inserted += 1
                for name, stat in stages.items():
                    rec.stages.upsert(StageRecord(
                        video_id=video_id, name=name, status=stat,
                    ))
                    stages_inserted += 1
    finally:
        rec.close()
    return {"runs_inserted": runs_inserted, "stages_inserted": stages_inserted}


def main() -> None:
    studio_db.migrate(DB_PATH)
    stats = backfill_from_output(PROJECT_ROOT / "output", DB_PATH)
    print(f"Backfill complete: {stats}")


if __name__ == "__main__":
    main()
