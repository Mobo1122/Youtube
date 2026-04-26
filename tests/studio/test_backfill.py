from __future__ import annotations
import json
from pathlib import Path
import pytest
from src.studio import db
from src.studio.recorder import StateRecorder
from scripts.backfill_db import backfill_from_output


@pytest.fixture
def output_tree(tmp_path: Path):
    """Fake output/ layout: output/{channel}/{video_id}/metadata.json"""
    vid_dir = tmp_path / "reddit_sleep" / "20260415_120000_abc123"
    vid_dir.mkdir(parents=True)
    (vid_dir / "metadata.json").write_text(json.dumps({
        "video_id": "20260415_120000_abc123",
        "channel_name": "reddit_sleep",
        "topic": "The Hotel",
        "stages": {
            "script_generation": "completed",
            "audio_production": "completed",
            "video_clip_generation": "failed",
        },
        "total_cost_usd": 1.42,
    }))
    return tmp_path


def test_backfill_inserts_run_and_stages(output_tree, tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    stats = backfill_from_output(output_dir=output_tree, db_path=dbp)
    assert stats["runs_inserted"] == 1

    rec = StateRecorder(dbp)
    try:
        runs = rec.runs.list()
        assert len(runs) == 1
        assert runs[0].status == "failed"  # derived from failed stage
        assert runs[0].failed_stage == "video_clip_generation"
        assert runs[0].channel == "reddit_sleep"
        assert runs[0].topic == "The Hotel"

        stage_names = {s.name: s.status for s in rec.list_stages(runs[0].video_id)}
        assert stage_names["script_generation"] == "completed"
        assert stage_names["video_clip_generation"] == "failed"
    finally:
        rec.close()


def test_backfill_is_idempotent(output_tree, tmp_path: Path):
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    backfill_from_output(output_dir=output_tree, db_path=dbp)
    # Second call should not duplicate
    stats = backfill_from_output(output_dir=output_tree, db_path=dbp)
    assert stats["runs_inserted"] == 0

    rec = StateRecorder(dbp)
    try:
        assert len(rec.runs.list()) == 1
    finally:
        rec.close()


def test_backfill_all_completed_becomes_completed_status(tmp_path: Path):
    out = tmp_path / "out"
    vid_dir = out / "horror_sleep" / "vid_ok"
    vid_dir.mkdir(parents=True)
    (vid_dir / "metadata.json").write_text(json.dumps({
        "video_id": "vid_ok",
        "channel_name": "horror_sleep",
        "topic": "X",
        "stages": {"script_generation": "completed", "audio_production": "completed"},
    }))
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    backfill_from_output(output_dir=out, db_path=dbp)

    rec = StateRecorder(dbp)
    try:
        runs = rec.runs.list()
        assert runs[0].status == "completed"
    finally:
        rec.close()


def test_backfill_skips_dirs_without_metadata(tmp_path: Path):
    out = tmp_path / "out"
    (out / "channel" / "vid1").mkdir(parents=True)
    # No metadata.json
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    stats = backfill_from_output(output_dir=out, db_path=dbp)
    assert stats["runs_inserted"] == 0


def test_backfill_uses_file_mtime_for_created_at(tmp_path: Path):
    import os
    out = tmp_path / "out"
    for channel, vid, mtime in [
        ("reddit_sleep", "old", 1_700_000_000),
        ("reddit_sleep", "new", 1_800_000_000),
    ]:
        d = out / channel / vid
        d.mkdir(parents=True)
        meta = d / "metadata.json"
        meta.write_text(f'{{"video_id": "{vid}", "topic": "t", "stages": {{}}}}')
        os.utime(meta, (mtime, mtime))
    dbp = tmp_path / "state.db"
    db.migrate(dbp)
    backfill_from_output(output_dir=out, db_path=dbp)

    rec = StateRecorder(dbp)
    try:
        runs = rec.runs.list()
        # list() orders by created_at DESC
        assert runs[0].video_id == "new"
        assert runs[0].created_at == 1_800_000_000
        assert runs[1].video_id == "old"
        assert runs[1].created_at == 1_700_000_000
    finally:
        rec.close()
