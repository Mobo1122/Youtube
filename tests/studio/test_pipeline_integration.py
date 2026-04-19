"""Integration test: pipeline runs end-to-end and writes all lifecycle events
to the studio DB. Uses AsyncMock for each stage to avoid real API calls."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from src.models import (
    AudioAssets,
    ScriptSegment,
    ThumbnailVariant,
    VideoAssets,
    VideoClip,
    VideoScript,
)
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder


@pytest.mark.asyncio
async def test_pipeline_run_records_full_lifecycle(tmp_path, monkeypatch):
    # Redirect studio DB + output dir to tmp
    test_db = tmp_path / "state.db"
    monkeypatch.setattr("src.studio._paths.DB_PATH", test_db)
    monkeypatch.setattr("src.pipeline.DB_PATH", test_db)
    studio_db.migrate(test_db)

    script = VideoScript(
        title="t",
        description="d",
        tags=[],
        script_segments=[
            ScriptSegment(
                segment_index=0,
                segment_type="content",
                narration_text="hi",
                visual_description="x",
                duration_estimate_seconds=5.0,
            )
        ],
        thumbnail_concept="c",
        estimated_total_duration=5.0,
    )

    audio = AudioAssets(
        narration_path=tmp_path / "n.mp3",
        narration_segment_paths=[],
        music_path=tmp_path / "m.mp3",
        sfx_paths=[],
        subtitle_path=tmp_path / "s.srt",
        total_duration_seconds=5.0,
    )
    clip = VideoClip(segment_index=0, clip_path=tmp_path / "c.mp4", duration_seconds=5.0)
    assets = VideoAssets(assembled_path=tmp_path / "final.mp4", total_duration_seconds=5.0)
    thumb = ThumbnailVariant(variant_index=0, path=tmp_path / "thumb.png")

    with patch("src.pipeline.ScriptGenerator") as sg, \
         patch("src.pipeline.AudioProducer") as ap, \
         patch("src.pipeline.VideoGenerator") as vg, \
         patch("src.pipeline.VideoAssembler") as va, \
         patch("src.pipeline.ThumbnailGenerator") as tg:
        sg.return_value.generate_script = AsyncMock(return_value=script)
        sg.return_value.save_script = lambda s, p: None
        ap.return_value.produce = AsyncMock(return_value=audio)
        vg.return_value.generate_all_clips = AsyncMock(return_value=[clip])
        va.return_value.assemble = AsyncMock(return_value=assets)
        tg.return_value.generate = AsyncMock(return_value=[thumb])

        from src.config import ChannelConfig, PipelineConfig
        from src.pipeline import _run_pipeline

        config = PipelineConfig.model_construct(output_dir=tmp_path / "output")
        channel = ChannelConfig.model_construct(
            name="test_channel",
            video_length_minutes=5,
            reddit_sourcing=None,
            shorts_enabled=False,
        )

        await _run_pipeline(
            topic="test topic",
            channel_name="test_channel",
            config=config,
            channel=channel,
            upload=False,
        )

    # Verify recorder wrote expected state
    rec = StateRecorder(test_db)
    try:
        runs = rec.runs.list(channel="test_channel")
        assert len(runs) == 1
        run = runs[0]
        assert run.topic == "test topic"
        assert run.status == "completed"

        stages = rec.list_stages(run.video_id)
        stage_names_completed = {s.name for s in stages if s.status == "completed"}
        # Upload skipped (upload=False), so 5 stages complete
        assert "script_generation" in stage_names_completed
        assert "audio_production" in stage_names_completed
        assert "video_clip_generation" in stage_names_completed
        assert "video_assembly" in stage_names_completed
        assert "thumbnail_generation" in stage_names_completed
    finally:
        rec.close()
