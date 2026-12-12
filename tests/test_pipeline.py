from __future__ import annotations

import json
from pathlib import Path
from typing import List
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from click.testing import CliRunner

from src.config import ChannelConfig, PipelineConfig
from src.models import (
    AudioAssets,
    PipelineState,
    StageStatus,
    ThumbnailVariant,
    UploadResult,
    VideoAssets,
    VideoClip,
    VideoScript,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_script() -> VideoScript:
    """Create a minimal VideoScript for testing."""
    return VideoScript(
        title="Test Video Title",
        description="A test video description.",
        tags=["test", "video"],
        script_segments=[
            {
                "segment_index": 0,
                "narration_text": "Hello world.",
                "visual_description": "A blue sky.",
                "duration_estimate_seconds": 10.0,
            }
        ],
        thumbnail_concept="A cool thumbnail",
        estimated_total_duration=10.0,
    )


def _make_audio_assets(tmp_path: Path) -> AudioAssets:
    """Create minimal AudioAssets for testing."""
    narration = tmp_path / "narration.mp3"
    narration.write_bytes(b"fake-audio")
    music = tmp_path / "music.mp3"
    music.write_bytes(b"fake-music")
    subtitle = tmp_path / "subtitles.srt"
    subtitle.write_text("1\n00:00:00,000 --> 00:00:10,000\nHello world.\n")
    return AudioAssets(
        narration_path=narration,
        narration_segment_paths=[narration],
        music_path=music,
        sfx_paths=[],
        subtitle_path=subtitle,
        total_duration_seconds=10.0,
    )


def _make_video_clips(tmp_path: Path) -> List[VideoClip]:
    """Create minimal VideoClip list for testing."""
    clip_path = tmp_path / "clip_000.mp4"
    clip_path.write_bytes(b"fake-video")
    return [
        VideoClip(
            segment_index=0,
            clip_path=clip_path,
            duration_seconds=10.0,
            is_fallback=True,
            cost_usd=0.0,
        )
    ]


def _make_video_assets(tmp_path: Path) -> VideoAssets:
    """Create minimal VideoAssets for testing."""
    assembled = tmp_path / "assembled.mp4"
    assembled.write_bytes(b"fake-assembled")
    shorts = tmp_path / "shorts.mp4"
    shorts.write_bytes(b"fake-shorts")
    return VideoAssets(
        assembled_path=assembled,
        shorts_path=shorts,
        total_duration_seconds=10.0,
    )


def _make_thumbnails(tmp_path: Path) -> List[ThumbnailVariant]:
    """Create minimal ThumbnailVariant list for testing."""
    thumb = tmp_path / "thumbnail_00.jpg"
    thumb.write_bytes(b"fake-image")
    return [ThumbnailVariant(variant_index=0, path=thumb)]


def _make_upload_result() -> UploadResult:
    return UploadResult(video_id="yt123", url="https://youtu.be/yt123", status="private")


def _write_channel_config(channel_dir: Path, name: str = "test_channel") -> Path:
    """Write a minimal channel YAML config file."""
    import yaml

    channel_path = channel_dir / f"{name}.yaml"
    channel_dir.mkdir(parents=True, exist_ok=True)
    data = {
        "name": name,
        "niche": "technology",
        "target_audience": "tech enthusiasts",
        "tone": "informative",
        "video_length_minutes": 8,
    }
    channel_path.write_text(yaml.dump(data))
    return channel_path


def _write_config_yaml(base_path: Path) -> Path:
    """Write a minimal pipeline config.yaml file."""
    import yaml

    config_path = base_path / "config.yaml"
    data = {
        "anthropic": {"api_key": "test-key"},
        "elevenlabs": {"api_key": "test-key"},
        "fal": {"api_key": "test-key"},
        "output_dir": str(base_path / "output"),
        "log_level": "WARNING",
    }
    config_path.write_text(yaml.dump(data))
    return config_path


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def runner():
    return CliRunner()


@pytest.fixture
def project_dir(tmp_path):
    """Set up a minimal project directory with config files."""
    config_path = _write_config_yaml(tmp_path)
    channels_dir = tmp_path / "channels"
    _write_channel_config(channels_dir, "test_channel")
    output_dir = tmp_path / "output"
    output_dir.mkdir(parents=True, exist_ok=True)
    return tmp_path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestRunCommandCallsAllStages:
    """test_run_command_calls_all_stages -- mock each module, verify the pipeline chains them in order."""

    @patch("src.pipeline.ThumbnailGenerator")
    @patch("src.runner.VideoAssembler")
    @patch("src.runner.VideoGenerator")
    @patch("src.runner.AudioProducer")
    @patch("src.pipeline.ScriptGenerator")
    @patch("src.pipeline.load_channel_config")
    @patch("src.pipeline.load_config")
    @patch("src.pipeline.generate_video_id", return_value="20260101_000000_abc123")
    @patch("src.pipeline.ensure_output_dirs")
    @patch("src.runner.save_pipeline_state")
    @patch("src.pipeline.load_pipeline_state", return_value=None)
    def test_run_command_calls_all_stages(
        self,
        mock_load_state,
        mock_save_state,
        mock_ensure_dirs,
        mock_gen_id,
        mock_load_config,
        mock_load_channel,
        mock_script_gen_cls,
        mock_audio_cls,
        mock_video_gen_cls,
        mock_assembler_cls,
        mock_thumb_cls,
        runner,
        tmp_path,
    ):
        # Set up dirs
        dirs = {
            "root": tmp_path / "output" / "test_channel" / "vid1",
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "segments",
            "audio_sfx": tmp_path / "audio" / "sfx",
            "video": tmp_path / "video",
            "video_clips": tmp_path / "video" / "clips",
            "thumbnails": tmp_path / "thumbnails",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        mock_ensure_dirs.return_value = dirs

        # Config mocks
        from src.config import PipelineConfig
        config = PipelineConfig(output_dir=tmp_path / "output")
        mock_load_config.return_value = config
        channel = ChannelConfig(name="test_channel")
        mock_load_channel.return_value = channel

        # Script generator
        script = _make_script()
        mock_script_gen = MagicMock()
        mock_script_gen.generate_script = AsyncMock(return_value=script)
        mock_script_gen.save_script = MagicMock()
        mock_script_gen_cls.return_value = mock_script_gen

        # Audio producer
        audio = _make_audio_assets(tmp_path)
        mock_audio = MagicMock()
        mock_audio.produce = AsyncMock(return_value=audio)
        mock_audio_cls.return_value = mock_audio

        # Video generator
        clips = _make_video_clips(tmp_path)
        mock_video_gen = MagicMock()
        mock_video_gen.generate_all_clips = AsyncMock(return_value=clips)
        mock_video_gen_cls.return_value = mock_video_gen

        # Video assembler
        video_assets = _make_video_assets(tmp_path)
        mock_assembler = MagicMock()
        mock_assembler.assemble = AsyncMock(return_value=video_assets)
        mock_assembler_cls.return_value = mock_assembler

        # Thumbnail generator
        thumbnails = _make_thumbnails(tmp_path)
        mock_thumb = MagicMock()
        mock_thumb.generate = AsyncMock(return_value=thumbnails)
        mock_thumb_cls.return_value = mock_thumb

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "run",
            "--topic", "Test Topic",
            "--channel", "test_channel",
            "--config", str(tmp_path / "config.yaml"),
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"

        # Verify all stages were called in order
        mock_script_gen.generate_script.assert_called_once_with("Test Topic", channel)
        mock_audio.produce.assert_called_once_with(script, dirs, channel)
        mock_video_gen.generate_all_clips.assert_called_once_with(script, dirs)
        mock_assembler.assemble.assert_called_once_with(
            clips, audio, dirs, make_shorts=channel.shorts_enabled,
        )
        mock_thumb.generate.assert_called_once_with(script, dirs, channel)

        # State should have been saved multiple times (after each stage)
        assert mock_save_state.call_count >= 5


class TestResumeSkipsCompletedStages:
    """test_resume_skips_completed_stages -- set stages in PipelineState, verify completed stages are skipped."""

    @patch("src.pipeline.ThumbnailGenerator")
    @patch("src.runner.VideoAssembler")
    @patch("src.runner.VideoGenerator")
    @patch("src.runner.AudioProducer")
    @patch("src.pipeline.ScriptGenerator")
    @patch("src.pipeline.load_channel_config")
    @patch("src.pipeline.load_config")
    @patch("src.pipeline.generate_video_id", return_value="20260101_000000_abc123")
    @patch("src.pipeline.ensure_output_dirs")
    @patch("src.runner.save_pipeline_state")
    @patch("src.pipeline.load_pipeline_state")
    def test_resume_skips_completed_stages(
        self,
        mock_load_state,
        mock_save_state,
        mock_ensure_dirs,
        mock_gen_id,
        mock_load_config,
        mock_load_channel,
        mock_script_gen_cls,
        mock_audio_cls,
        mock_video_gen_cls,
        mock_assembler_cls,
        mock_thumb_cls,
        runner,
        tmp_path,
    ):
        dirs = {
            "root": tmp_path / "output" / "test_channel" / "vid1",
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "segments",
            "audio_sfx": tmp_path / "audio" / "sfx",
            "video": tmp_path / "video",
            "video_clips": tmp_path / "video" / "clips",
            "thumbnails": tmp_path / "thumbnails",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        mock_ensure_dirs.return_value = dirs

        config = PipelineConfig(output_dir=tmp_path / "output")
        mock_load_config.return_value = config
        channel = ChannelConfig(name="test_channel")
        mock_load_channel.return_value = channel

        # Create state with script_generation and audio_production already completed
        script = _make_script()
        audio = _make_audio_assets(tmp_path)
        existing_state = PipelineState(
            video_id="20260101_000000_abc123",
            channel_name="test_channel",
            topic="Test Topic",
            stages={
                "script_generation": StageStatus.COMPLETED,
                "audio_production": StageStatus.COMPLETED,
            },
            script=script,
            audio=audio,
        )
        mock_load_state.return_value = existing_state

        # Script gen should NOT be called (already completed)
        mock_script_gen = MagicMock()
        mock_script_gen.generate_script = AsyncMock()
        mock_script_gen_cls.return_value = mock_script_gen

        # Audio should NOT be called (already completed)
        mock_audio = MagicMock()
        mock_audio.produce = AsyncMock()
        mock_audio_cls.return_value = mock_audio

        # Video generator should be called
        clips = _make_video_clips(tmp_path)
        mock_video_gen = MagicMock()
        mock_video_gen.generate_all_clips = AsyncMock(return_value=clips)
        mock_video_gen_cls.return_value = mock_video_gen

        # Video assembler should be called
        video_assets = _make_video_assets(tmp_path)
        mock_assembler = MagicMock()
        mock_assembler.assemble = AsyncMock(return_value=video_assets)
        mock_assembler_cls.return_value = mock_assembler

        # Thumbnail generator should be called
        thumbnails = _make_thumbnails(tmp_path)
        mock_thumb = MagicMock()
        mock_thumb.generate = AsyncMock(return_value=thumbnails)
        mock_thumb_cls.return_value = mock_thumb

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "run",
            "--topic", "Test Topic",
            "--channel", "test_channel",
            "--config", str(tmp_path / "config.yaml"),
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"

        # Script and audio should NOT have been called (already completed)
        mock_script_gen.generate_script.assert_not_called()
        mock_audio.produce.assert_not_called()

        # Remaining stages should have been called
        mock_video_gen.generate_all_clips.assert_called_once()
        mock_assembler.assemble.assert_called_once()
        mock_thumb.generate.assert_called_once()


class TestCostReportAggregates:
    """test_cost_report_aggregates -- verify cost totals are printed."""

    def test_cost_report_aggregates(self, runner, tmp_path):
        """Write multiple metadata.json files and verify the cost report sums them."""
        output_dir = tmp_path / "output"

        # Create two video output dirs with metadata.json
        vid1_dir = output_dir / "channel_a" / "vid1"
        vid1_dir.mkdir(parents=True)
        state1 = PipelineState(
            video_id="vid1",
            channel_name="channel_a",
            topic="Topic 1",
            total_cost_usd=1.50,
        )
        (vid1_dir / "metadata.json").write_text(state1.model_dump_json(indent=2))

        vid2_dir = output_dir / "channel_a" / "vid2"
        vid2_dir.mkdir(parents=True)
        state2 = PipelineState(
            video_id="vid2",
            channel_name="channel_a",
            topic="Topic 2",
            total_cost_usd=2.75,
        )
        (vid2_dir / "metadata.json").write_text(state2.model_dump_json(indent=2))

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "cost-report",
            "--output-dir", str(output_dir),
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"
        # Verify totals are printed (1.50 + 2.75 = 4.25)
        assert "4.25" in result.output
        # Verify individual video costs appear
        assert "1.50" in result.output or "1.5" in result.output
        assert "2.75" in result.output


class TestRunCommandPrintsCostSummary:
    """Verify that the run command prints a cost summary at the end."""

    @patch("src.pipeline.ThumbnailGenerator")
    @patch("src.runner.VideoAssembler")
    @patch("src.runner.VideoGenerator")
    @patch("src.runner.AudioProducer")
    @patch("src.pipeline.ScriptGenerator")
    @patch("src.pipeline.load_channel_config")
    @patch("src.pipeline.load_config")
    @patch("src.pipeline.generate_video_id", return_value="20260101_000000_abc123")
    @patch("src.pipeline.ensure_output_dirs")
    @patch("src.runner.save_pipeline_state")
    @patch("src.pipeline.load_pipeline_state", return_value=None)
    def test_run_prints_cost_summary(
        self,
        mock_load_state,
        mock_save_state,
        mock_ensure_dirs,
        mock_gen_id,
        mock_load_config,
        mock_load_channel,
        mock_script_gen_cls,
        mock_audio_cls,
        mock_video_gen_cls,
        mock_assembler_cls,
        mock_thumb_cls,
        runner,
        tmp_path,
    ):
        dirs = {
            "root": tmp_path / "output" / "test_channel" / "vid1",
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "segments",
            "audio_sfx": tmp_path / "audio" / "sfx",
            "video": tmp_path / "video",
            "video_clips": tmp_path / "video" / "clips",
            "thumbnails": tmp_path / "thumbnails",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        mock_ensure_dirs.return_value = dirs

        config = PipelineConfig(output_dir=tmp_path / "output")
        mock_load_config.return_value = config
        channel = ChannelConfig(name="test_channel")
        mock_load_channel.return_value = channel

        script = _make_script()
        mock_sg = MagicMock()
        mock_sg.generate_script = AsyncMock(return_value=script)
        mock_sg.save_script = MagicMock()
        mock_script_gen_cls.return_value = mock_sg

        audio = _make_audio_assets(tmp_path)
        mock_ap = MagicMock()
        mock_ap.produce = AsyncMock(return_value=audio)
        mock_audio_cls.return_value = mock_ap

        clips = _make_video_clips(tmp_path)
        mock_vg = MagicMock()
        mock_vg.generate_all_clips = AsyncMock(return_value=clips)
        mock_video_gen_cls.return_value = mock_vg

        video_assets = _make_video_assets(tmp_path)
        mock_va = MagicMock()
        mock_va.assemble = AsyncMock(return_value=video_assets)
        mock_assembler_cls.return_value = mock_va

        thumbnails = _make_thumbnails(tmp_path)
        mock_tg = MagicMock()
        mock_tg.generate = AsyncMock(return_value=thumbnails)
        mock_thumb_cls.return_value = mock_tg

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "run",
            "--topic", "Test Topic",
            "--channel", "test_channel",
            "--config", str(tmp_path / "config.yaml"),
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"
        # Should contain cost summary output
        assert "cost" in result.output.lower() or "Cost" in result.output


class TestBatchCommand:
    """Verify the batch command reads topics from CSV and runs multiple pipelines."""

    @patch("src.pipeline.ThumbnailGenerator")
    @patch("src.runner.VideoAssembler")
    @patch("src.runner.VideoGenerator")
    @patch("src.runner.AudioProducer")
    @patch("src.pipeline.ScriptGenerator")
    @patch("src.pipeline.load_channel_config")
    @patch("src.pipeline.load_config")
    @patch("src.pipeline.generate_video_id", return_value="20260101_000000_abc123")
    @patch("src.pipeline.ensure_output_dirs")
    @patch("src.runner.save_pipeline_state")
    @patch("src.pipeline.load_pipeline_state", return_value=None)
    def test_batch_reads_csv(
        self,
        mock_load_state,
        mock_save_state,
        mock_ensure_dirs,
        mock_gen_id,
        mock_load_config,
        mock_load_channel,
        mock_script_gen_cls,
        mock_audio_cls,
        mock_video_gen_cls,
        mock_assembler_cls,
        mock_thumb_cls,
        runner,
        tmp_path,
    ):
        # Write a CSV with topics
        csv_path = tmp_path / "topics.csv"
        csv_path.write_text("Topic One\nTopic Two\n")

        dirs = {
            "root": tmp_path / "output" / "test_channel" / "vid1",
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "segments",
            "audio_sfx": tmp_path / "audio" / "sfx",
            "video": tmp_path / "video",
            "video_clips": tmp_path / "video" / "clips",
            "thumbnails": tmp_path / "thumbnails",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        mock_ensure_dirs.return_value = dirs

        config = PipelineConfig(output_dir=tmp_path / "output")
        mock_load_config.return_value = config
        channel = ChannelConfig(name="test_channel")
        mock_load_channel.return_value = channel

        script = _make_script()
        mock_sg = MagicMock()
        mock_sg.generate_script = AsyncMock(return_value=script)
        mock_sg.save_script = MagicMock()
        mock_script_gen_cls.return_value = mock_sg

        audio = _make_audio_assets(tmp_path)
        mock_ap = MagicMock()
        mock_ap.produce = AsyncMock(return_value=audio)
        mock_audio_cls.return_value = mock_ap

        clips = _make_video_clips(tmp_path)
        mock_vg = MagicMock()
        mock_vg.generate_all_clips = AsyncMock(return_value=clips)
        mock_video_gen_cls.return_value = mock_vg

        video_assets = _make_video_assets(tmp_path)
        mock_va = MagicMock()
        mock_va.assemble = AsyncMock(return_value=video_assets)
        mock_assembler_cls.return_value = mock_va

        thumbnails = _make_thumbnails(tmp_path)
        mock_tg = MagicMock()
        mock_tg.generate = AsyncMock(return_value=thumbnails)
        mock_thumb_cls.return_value = mock_tg

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "batch",
            "--topics", str(csv_path),
            "--channel", "test_channel",
            "--config", str(tmp_path / "config.yaml"),
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"
        # Script generator should be called twice (once per topic)
        assert mock_sg.generate_script.call_count == 2


class TestBatchCommandJson:
    """Verify the batch command also handles JSON topic files."""

    @patch("src.pipeline.ThumbnailGenerator")
    @patch("src.runner.VideoAssembler")
    @patch("src.runner.VideoGenerator")
    @patch("src.runner.AudioProducer")
    @patch("src.pipeline.ScriptGenerator")
    @patch("src.pipeline.load_channel_config")
    @patch("src.pipeline.load_config")
    @patch("src.pipeline.generate_video_id", return_value="20260101_000000_abc123")
    @patch("src.pipeline.ensure_output_dirs")
    @patch("src.runner.save_pipeline_state")
    @patch("src.pipeline.load_pipeline_state", return_value=None)
    def test_batch_reads_json(
        self,
        mock_load_state,
        mock_save_state,
        mock_ensure_dirs,
        mock_gen_id,
        mock_load_config,
        mock_load_channel,
        mock_script_gen_cls,
        mock_audio_cls,
        mock_video_gen_cls,
        mock_assembler_cls,
        mock_thumb_cls,
        runner,
        tmp_path,
    ):
        # Write a JSON file with topics
        json_path = tmp_path / "topics.json"
        json_path.write_text(json.dumps(["JSON Topic A", "JSON Topic B", "JSON Topic C"]))

        dirs = {
            "root": tmp_path / "output" / "test_channel" / "vid1",
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "segments",
            "audio_sfx": tmp_path / "audio" / "sfx",
            "video": tmp_path / "video",
            "video_clips": tmp_path / "video" / "clips",
            "thumbnails": tmp_path / "thumbnails",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        mock_ensure_dirs.return_value = dirs

        config = PipelineConfig(output_dir=tmp_path / "output")
        mock_load_config.return_value = config
        channel = ChannelConfig(name="test_channel")
        mock_load_channel.return_value = channel

        script = _make_script()
        mock_sg = MagicMock()
        mock_sg.generate_script = AsyncMock(return_value=script)
        mock_sg.save_script = MagicMock()
        mock_script_gen_cls.return_value = mock_sg

        audio = _make_audio_assets(tmp_path)
        mock_ap = MagicMock()
        mock_ap.produce = AsyncMock(return_value=audio)
        mock_audio_cls.return_value = mock_ap

        clips = _make_video_clips(tmp_path)
        mock_vg = MagicMock()
        mock_vg.generate_all_clips = AsyncMock(return_value=clips)
        mock_video_gen_cls.return_value = mock_vg

        video_assets = _make_video_assets(tmp_path)
        mock_va = MagicMock()
        mock_va.assemble = AsyncMock(return_value=video_assets)
        mock_assembler_cls.return_value = mock_va

        thumbnails = _make_thumbnails(tmp_path)
        mock_tg = MagicMock()
        mock_tg.generate = AsyncMock(return_value=thumbnails)
        mock_thumb_cls.return_value = mock_tg

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "batch",
            "--topics", str(json_path),
            "--channel", "test_channel",
            "--config", str(tmp_path / "config.yaml"),
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"
        # Script generator should be called 3 times (once per topic)
        assert mock_sg.generate_script.call_count == 3


class TestStageCommand:
    """Verify the stage subcommand can run individual stages."""

    @patch("src.pipeline.ThumbnailGenerator")
    @patch("src.runner.VideoAssembler")
    @patch("src.runner.VideoGenerator")
    @patch("src.runner.AudioProducer")
    @patch("src.pipeline.ScriptGenerator")
    @patch("src.pipeline.load_channel_config")
    @patch("src.pipeline.load_config")
    def test_stage_script_generation(
        self,
        mock_load_config,
        mock_load_channel,
        mock_script_gen_cls,
        mock_audio_cls,
        mock_video_gen_cls,
        mock_assembler_cls,
        mock_thumb_cls,
        runner,
        tmp_path,
    ):
        config = PipelineConfig(output_dir=tmp_path / "output")
        mock_load_config.return_value = config
        channel = ChannelConfig(name="test_channel")
        mock_load_channel.return_value = channel

        script = _make_script()
        mock_sg = MagicMock()
        mock_sg.generate_script = AsyncMock(return_value=script)
        mock_sg.save_script = MagicMock()
        mock_script_gen_cls.return_value = mock_sg

        # Create input JSON with topic and channel
        input_data = {"topic": "Stage Test", "channel": "test_channel"}
        input_path = tmp_path / "input.json"
        input_path.write_text(json.dumps(input_data))

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "stage",
            "script_generation",
            "--input", str(input_path),
            "--config", str(tmp_path / "config.yaml"),
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"
        mock_sg.generate_script.assert_called_once()


class TestRunWithUploadFlag:
    """Verify the --upload flag triggers the YouTube upload stage."""

    @patch("src.pipeline.YouTubeUploader")
    @patch("src.pipeline.ThumbnailGenerator")
    @patch("src.runner.VideoAssembler")
    @patch("src.runner.VideoGenerator")
    @patch("src.runner.AudioProducer")
    @patch("src.pipeline.ScriptGenerator")
    @patch("src.pipeline.load_channel_config")
    @patch("src.pipeline.load_config")
    @patch("src.pipeline.generate_video_id", return_value="20260101_000000_abc123")
    @patch("src.pipeline.ensure_output_dirs")
    @patch("src.runner.save_pipeline_state")
    @patch("src.pipeline.load_pipeline_state", return_value=None)
    def test_upload_flag_triggers_upload(
        self,
        mock_load_state,
        mock_save_state,
        mock_ensure_dirs,
        mock_gen_id,
        mock_load_config,
        mock_load_channel,
        mock_script_gen_cls,
        mock_audio_cls,
        mock_video_gen_cls,
        mock_assembler_cls,
        mock_thumb_cls,
        mock_uploader_cls,
        runner,
        tmp_path,
    ):
        dirs = {
            "root": tmp_path / "output" / "test_channel" / "vid1",
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "segments",
            "audio_sfx": tmp_path / "audio" / "sfx",
            "video": tmp_path / "video",
            "video_clips": tmp_path / "video" / "clips",
            "thumbnails": tmp_path / "thumbnails",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)
        mock_ensure_dirs.return_value = dirs

        config = PipelineConfig(output_dir=tmp_path / "output")
        mock_load_config.return_value = config
        channel = ChannelConfig(name="test_channel")
        mock_load_channel.return_value = channel

        script = _make_script()
        mock_sg = MagicMock()
        mock_sg.generate_script = AsyncMock(return_value=script)
        mock_sg.save_script = MagicMock()
        mock_script_gen_cls.return_value = mock_sg

        audio = _make_audio_assets(tmp_path)
        mock_ap = MagicMock()
        mock_ap.produce = AsyncMock(return_value=audio)
        mock_audio_cls.return_value = mock_ap

        clips = _make_video_clips(tmp_path)
        mock_vg = MagicMock()
        mock_vg.generate_all_clips = AsyncMock(return_value=clips)
        mock_video_gen_cls.return_value = mock_vg

        video_assets = _make_video_assets(tmp_path)
        mock_va = MagicMock()
        mock_va.assemble = AsyncMock(return_value=video_assets)
        mock_assembler_cls.return_value = mock_va

        thumbnails = _make_thumbnails(tmp_path)
        mock_tg = MagicMock()
        mock_tg.generate = AsyncMock(return_value=thumbnails)
        mock_thumb_cls.return_value = mock_tg

        upload_result = _make_upload_result()
        mock_uploader = MagicMock()
        mock_uploader.upload = MagicMock(return_value=upload_result)
        mock_uploader_cls.return_value = mock_uploader

        from src.pipeline import cli

        result = runner.invoke(cli, [
            "run",
            "--topic", "Test Topic",
            "--channel", "test_channel",
            "--config", str(tmp_path / "config.yaml"),
            "--upload",
        ])

        assert result.exit_code == 0, f"CLI failed: {result.output}\n{result.exception}"
        # Main video + Shorts = 2 upload calls
        assert mock_uploader.upload.call_count == 2
        # First call should be the main video
        first_call = mock_uploader.upload.call_args_list[0]
        assert first_call.kwargs["video_path"] == video_assets.assembled_path
        # Second call should be the Shorts version
        second_call = mock_uploader.upload.call_args_list[1]
        assert second_call.kwargs["video_path"] == video_assets.shorts_path
        assert "#shorts" in second_call.kwargs["title"]
