from __future__ import annotations
from pathlib import Path
from unittest.mock import AsyncMock, patch
import pytest

from src.models import AudioAssets, ScriptSegment, ThumbnailVariant, VideoAssets, VideoClip, VideoScript
from src.studio import actions as actions_module
from src.studio import db as studio_db
from src.studio.recorder import StateRecorder


@pytest.mark.asyncio
async def test_pipeline_cancels_when_action_file_present(tmp_path, monkeypatch):
    # Redirect DB + actions + logs to tmp
    test_db = tmp_path / "state.db"
    monkeypatch.setattr("src.studio._paths.DB_PATH", test_db)
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr("src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr("src.studio._paths.ACTIONS_CONSUMED_DIR", tmp_path / "studio" / "actions" / "consumed")
    monkeypatch.setattr("src.studio._paths.LOGS_DIR", tmp_path / "studio" / "logs")
    monkeypatch.setattr("src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr("src.studio.actions.ACTIONS_CONSUMED_DIR", tmp_path / "studio" / "actions" / "consumed")
    monkeypatch.setattr("src.pipeline.DB_PATH", test_db)
    studio_db.migrate(test_db)

    # Pre-write a cancel action for the video_id we will generate. We don't know the id yet,
    # so we patch generate_video_id to return a fixed id.
    VID = "test_vid_cancel"
    monkeypatch.setattr("src.pipeline.generate_video_id", lambda: VID)
    actions_module.write_action("cancel", {"video_id": VID})

    # Mock the script stage so cancel fires before any API call
    script = VideoScript(
        title="t", description="d", tags=[],
        script_segments=[ScriptSegment(
            segment_index=0, segment_type="content",
            narration_text="hi", visual_description="x",
            duration_estimate_seconds=5.0,
        )],
        thumbnail_concept="c", estimated_total_duration=5.0,
    )

    with patch("src.pipeline.ScriptGenerator") as sg:
        sg.return_value.generate_script = AsyncMock(return_value=script)
        sg.return_value.save_script = lambda s, p: None

        from src.config import ChannelConfig, PipelineConfig
        from src.pipeline import _run_pipeline

        config = PipelineConfig.model_construct(output_dir=tmp_path / "output")
        channel = ChannelConfig.model_construct(
            name="test_channel", video_length_minutes=5,
            reddit_sourcing=None, shorts_enabled=False,
        )

        await _run_pipeline(
            topic="t", channel_name="test_channel",
            config=config, channel=channel, upload=False,
        )

    rec = StateRecorder(test_db)
    try:
        run = rec.get_run(VID)
        assert run is not None
        assert run.status == "cancelled"
    finally:
        rec.close()
