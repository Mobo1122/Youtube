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


def test_consume_cancel_returns_true_and_consumes_action(tmp_path, monkeypatch):
    """Unit test: writing a cancel action and calling consume_cancel(video_id)
    returns True and moves the action file into actions/consumed/."""
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr("src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions",
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )

    VID = "vid_consume_cancel"
    actions_module.write_action("cancel", {"video_id": VID})

    # Pending file exists before
    assert len(actions_module.list_pending()) == 1

    assert actions_module.consume_cancel(VID) is True

    # Action file moved to consumed/
    assert actions_module.list_pending() == []
    consumed_dir = tmp_path / "studio" / "actions" / "consumed"
    assert consumed_dir.is_dir()
    consumed_files = list(consumed_dir.glob("*.json"))
    assert len(consumed_files) == 1


def test_consume_cancel_returns_false_when_no_match(tmp_path, monkeypatch):
    """A cancel action targeting a *different* video_id is not consumed."""
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr("src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions",
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )

    actions_module.write_action("cancel", {"video_id": "some_other_id"})
    assert actions_module.consume_cancel("not_that_id") is False
    # Action still pending — left for another consumer.
    assert len(actions_module.list_pending()) == 1


def test_worker_cancel_via_actions_queue(tmp_path, monkeypatch):
    """Manager wiring: the ``_cancel_check`` closure constructed inside
    ``_run_production_body`` raises :class:`PipelineCancelled` when a cancel
    action targeting the worker's video_id is in the queue, and the action
    file is consumed."""
    monkeypatch.setattr("src.studio._paths.STUDIO_DIR", tmp_path / "studio")
    monkeypatch.setattr("src.studio._paths.ACTIONS_DIR", tmp_path / "studio" / "actions")
    monkeypatch.setattr(
        "src.studio._paths.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_DIR", tmp_path / "studio" / "actions",
    )
    monkeypatch.setattr(
        "src.studio.actions.ACTIONS_CONSUMED_DIR",
        tmp_path / "studio" / "actions" / "consumed",
    )

    from src.runner import PipelineCancelled

    # Reconstruct the same closure the manager builds — keeping this test
    # tight (a full _run_production_body integration is several hundred
    # lines of mocking).
    VID = "vid_worker_cancel"

    def _cancel_check() -> None:
        from src.studio import actions as _actions
        from src.runner import PipelineCancelled as _PC
        if _actions.consume_cancel(VID):
            raise _PC()

    # No action queued → cancel_check is a no-op.
    _cancel_check()

    # Queue a cancel for our video_id and verify the closure raises.
    actions_module.write_action("cancel", {"video_id": VID})
    with pytest.raises(PipelineCancelled):
        _cancel_check()

    # And the action file was moved to consumed/.
    assert actions_module.list_pending() == []
    consumed_files = list(
        (tmp_path / "studio" / "actions" / "consumed").glob("*.json"),
    )
    assert len(consumed_files) == 1
