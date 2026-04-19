from __future__ import annotations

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


def _redirect_studio_paths(tmp_path, monkeypatch):
    test_db = tmp_path / "state.db"
    monkeypatch.setattr("src.studio._paths.DB_PATH", test_db)
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions"
    )
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )
    monkeypatch.setattr("src.studio._paths.LOGS_DIR", tmp_path / "studio" / "logs")
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions"
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )
    monkeypatch.setattr("src.pipeline.DB_PATH", test_db)
    studio_db.migrate(test_db)
    return test_db


def _fake_script() -> VideoScript:
    return VideoScript(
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


@pytest.mark.asyncio
async def test_pipeline_pauses_at_script_gate_and_resumes_on_approve(
    tmp_path, monkeypatch,
):
    test_db = _redirect_studio_paths(tmp_path, monkeypatch)

    VID = "test_vid_gate_ok"
    monkeypatch.setattr("src.pipeline.generate_video_id", lambda: VID)

    script = _fake_script()
    audio = AudioAssets(
        narration_path=tmp_path / "n.mp3",
        narration_segment_paths=[],
        music_path=tmp_path / "m.mp3",
        sfx_paths=[],
        subtitle_path=tmp_path / "s.srt",
        total_duration_seconds=5.0,
    )
    clip = VideoClip(
        segment_index=0, clip_path=tmp_path / "c.mp4", duration_seconds=5.0,
    )
    assets = VideoAssets(
        assembled_path=tmp_path / "final.mp4", total_duration_seconds=5.0,
    )
    thumb = ThumbnailVariant(variant_index=0, path=tmp_path / "thumb.png")

    with patch(
        "src.pipeline._wait_for_gate_decision", return_value="approve"
    ) as mock_gate, patch("src.pipeline.ScriptGenerator") as sg, patch(
        "src.pipeline.AudioProducer"
    ) as ap, patch("src.pipeline.VideoGenerator") as vg, patch(
        "src.pipeline.VideoAssembler"
    ) as va, patch("src.pipeline.ThumbnailGenerator") as tg:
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
            topic="t",
            channel_name="test_channel",
            config=config,
            channel=channel,
            upload=False,
        )
    mock_gate.assert_called()  # script gate was hit

    rec = StateRecorder(test_db)
    try:
        run = rec.get_run(VID)
        assert run is not None
        assert run.status == "completed"
    finally:
        rec.close()


@pytest.mark.asyncio
async def test_pipeline_cancels_on_gate_reject(tmp_path, monkeypatch):
    test_db = _redirect_studio_paths(tmp_path, monkeypatch)

    VID = "vid_reject"
    monkeypatch.setattr("src.pipeline.generate_video_id", lambda: VID)

    script = _fake_script()

    with patch(
        "src.pipeline._wait_for_gate_decision", return_value="reject"
    ), patch("src.pipeline.ScriptGenerator") as sg:
        sg.return_value.generate_script = AsyncMock(return_value=script)
        sg.return_value.save_script = lambda s, p: None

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
            topic="t",
            channel_name="test_channel",
            config=config,
            channel=channel,
            upload=False,
        )

    rec = StateRecorder(test_db)
    try:
        run = rec.get_run(VID)
        assert run is not None
        assert run.status == "cancelled"
        assert "reject" in (run.failure_reason or "")
    finally:
        rec.close()


@pytest.mark.asyncio
async def test_pipeline_regenerate_clears_script_and_cancels(tmp_path, monkeypatch):
    test_db = _redirect_studio_paths(tmp_path, monkeypatch)

    VID = "vid_regen"
    monkeypatch.setattr("src.pipeline.generate_video_id", lambda: VID)

    script = _fake_script()

    with patch(
        "src.pipeline._wait_for_gate_decision", return_value="regenerate"
    ), patch("src.pipeline.ScriptGenerator") as sg:
        sg.return_value.generate_script = AsyncMock(return_value=script)
        sg.return_value.save_script = lambda s, p: None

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
            topic="t",
            channel_name="test_channel",
            config=config,
            channel=channel,
            upload=False,
        )

    rec = StateRecorder(test_db)
    try:
        run = rec.get_run(VID)
        assert run is not None
        assert run.status == "cancelled"
        assert "regenerate" in (run.failure_reason or "")
    finally:
        rec.close()
