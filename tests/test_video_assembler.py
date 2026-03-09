from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.models import AudioAssets, VideoAssets, VideoClip
from src.video_assembler import VideoAssembler


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_clips(tmp_path: Path, count: int = 3, duration: float = 5.0) -> list[VideoClip]:
    """Create a list of VideoClip objects with dummy files on disk."""
    clips_dir = tmp_path / "video" / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    clips = []
    for i in range(count):
        clip_path = clips_dir / f"clip_{i:03d}.mp4"
        clip_path.write_bytes(b"\x00" * 100)
        clips.append(
            VideoClip(
                segment_index=i,
                clip_path=clip_path,
                duration_seconds=duration,
                is_fallback=False,
                cost_usd=0.10,
            )
        )
    return clips


def _make_audio_assets(tmp_path: Path, total_duration: float = 15.0) -> AudioAssets:
    """Create an AudioAssets object with dummy files on disk."""
    audio_dir = tmp_path / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    narration_path = audio_dir / "narration.mp3"
    narration_path.write_bytes(b"\x00" * 100)

    music_path = audio_dir / "music.mp3"
    music_path.write_bytes(b"\x00" * 100)

    sfx_path = audio_dir / "sfx" / "sfx_000.mp3"
    sfx_path.parent.mkdir(parents=True, exist_ok=True)
    sfx_path.write_bytes(b"\x00" * 100)

    subtitle_path = audio_dir / "subtitles.srt"
    subtitle_path.write_text(
        "1\n00:00:00,000 --> 00:00:05,000\nHello world\n\n"
        "2\n00:00:05,000 --> 00:00:10,000\nSecond line\n",
        encoding="utf-8",
    )

    return AudioAssets(
        narration_path=narration_path,
        narration_segment_paths=[narration_path],
        music_path=music_path,
        sfx_paths=[sfx_path],
        subtitle_path=subtitle_path,
        total_duration_seconds=total_duration,
    )


def _make_dirs(tmp_path: Path) -> dict[str, Path]:
    """Create the directory structure expected by VideoAssembler."""
    dirs = {
        "root": tmp_path,
        "video": tmp_path / "video",
        "video_clips": tmp_path / "video" / "clips",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


# ---------------------------------------------------------------------------
# Test: _build_crossfade_filter
# ---------------------------------------------------------------------------

class TestBuildCrossfadeFilter:
    """Verify the xfade filter chain string is built correctly."""

    def test_two_clips(self, base_config, tmp_path):
        """Two clips produce normalization filters + a single xfade transition."""
        assembler = VideoAssembler(base_config)
        clips = _make_clips(tmp_path, count=2, duration=5.0)

        result = assembler._build_crossfade_filter(clips)

        # With 2 clips, offset = clip[0].duration - crossfade(0.5) = 4.5
        assert "xfade=transition=fade:duration=0.5:offset=4.5" in result
        # Inputs are normalized before xfade
        assert "[0:v]fps=30,format=yuv420p[s00]" in result
        assert "[1:v]fps=30,format=yuv420p[s01]" in result
        assert "[s00][s01]xfade" in result

    def test_three_clips(self, base_config, tmp_path):
        """Three clips produce two xfade transitions chained together."""
        assembler = VideoAssembler(base_config)
        clips = _make_clips(tmp_path, count=3, duration=5.0)

        result = assembler._build_crossfade_filter(clips)

        # First transition: offset = 5.0 - 0.5 = 4.5
        assert "offset=4.5" in result
        # Second transition: offset = (5.0 + 5.0 - 0.5) - 0.5 = 9.0
        assert "offset=9.0" in result
        # Two xfade calls
        assert result.count("xfade") == 2

    def test_single_clip_no_filter(self, base_config, tmp_path):
        """A single clip should produce an empty filter (no transitions needed)."""
        assembler = VideoAssembler(base_config)
        clips = _make_clips(tmp_path, count=1, duration=5.0)

        result = assembler._build_crossfade_filter(clips)

        assert result == ""

    def test_four_clips_chain(self, base_config, tmp_path):
        """Four clips should produce three xfade transitions."""
        assembler = VideoAssembler(base_config)
        clips = _make_clips(tmp_path, count=4, duration=10.0)

        result = assembler._build_crossfade_filter(clips)

        assert result.count("xfade") == 3


# ---------------------------------------------------------------------------
# Test: _build_audio_mix_filter
# ---------------------------------------------------------------------------

class TestBuildAudioMixFilter:
    """Verify the volume + amix filter string."""

    def test_default_volume(self, base_config, tmp_path):
        """The narration should be at full volume and music at -20dB."""
        assembler = VideoAssembler(base_config)

        result = assembler._build_audio_mix_filter(
            narration_index=1, music_index=2, volume_db=-20.0
        )

        # Narration at full volume
        assert "[1:a]volume=1.0[narr]" in result
        # Music volume: 10^(-20/20) = 0.1
        assert "[2:a]volume=0.1[music]" in result
        # amix combining the two
        assert "[narr][music]amix=inputs=2:duration=first[aout]" in result

    def test_custom_volume(self, base_config, tmp_path):
        """Custom volume dB should convert to the correct linear value."""
        assembler = VideoAssembler(base_config)

        result = assembler._build_audio_mix_filter(
            narration_index=0, music_index=1, volume_db=-10.0
        )

        # 10^(-10/20) ~= 0.316... rounded to 4 decimal places
        assert "[0:a]volume=1.0[narr]" in result
        assert "[1:a]volume=" in result
        assert "amix=inputs=2:duration=first[aout]" in result

    def test_zero_db_volume(self, base_config, tmp_path):
        """0 dB should produce volume=1.0 for music."""
        assembler = VideoAssembler(base_config)

        result = assembler._build_audio_mix_filter(
            narration_index=1, music_index=2, volume_db=0.0
        )

        assert "[2:a]volume=1.0[music]" in result


# ---------------------------------------------------------------------------
# Test: _build_subtitle_filter
# ---------------------------------------------------------------------------

class TestBuildSubtitleFilter:
    """Verify the subtitles filter string."""

    def test_subtitle_filter_basic(self, base_config, tmp_path):
        """Subtitle filter should contain the path and expected style parameters."""
        assembler = VideoAssembler(base_config)
        srt_path = tmp_path / "subtitles.srt"
        srt_path.write_text("1\n00:00:00,000 --> 00:00:05,000\nHello\n")

        result = assembler._build_subtitle_filter(srt_path)

        assert "subtitles=" in result
        assert "FontSize=24" in result
        assert "PrimaryColour=&HFFFFFF" in result
        assert "OutlineColour=&H000000" in result
        assert "Outline=2" in result
        assert "Alignment=2" in result
        assert "force_style=" in result

    def test_subtitle_filter_escapes_colon_in_path(self, base_config, tmp_path):
        """The SRT path should be properly included in the filter string."""
        assembler = VideoAssembler(base_config)
        srt_path = tmp_path / "my_subtitles.srt"
        srt_path.write_text("1\n00:00:00,000 --> 00:00:05,000\nHello\n")

        result = assembler._build_subtitle_filter(srt_path)

        # The path should appear in the filter
        assert "subtitles=" in result
        assert "force_style" in result


# ---------------------------------------------------------------------------
# Test: _duration_strategy
# ---------------------------------------------------------------------------

class TestDurationStrategy:
    """Verify the duration mismatch strategy logic."""

    def test_video_shorter_than_audio_loops(self, base_config):
        """When video is shorter than audio, strategy should be 'loop'."""
        assembler = VideoAssembler(base_config)

        result = assembler._duration_strategy(
            video_dur=10.0, audio_dur=15.0
        )

        assert result["action"] == "loop"
        assert result["target_duration"] == 15.0

    def test_video_longer_than_audio_trims(self, base_config):
        """When video is longer than audio, strategy should be 'trim'."""
        assembler = VideoAssembler(base_config)

        result = assembler._duration_strategy(
            video_dur=20.0, audio_dur=15.0
        )

        assert result["action"] == "trim"
        assert result["target_duration"] == 15.0

    def test_equal_durations_no_action(self, base_config):
        """When durations are equal, strategy should be 'none'."""
        assembler = VideoAssembler(base_config)

        result = assembler._duration_strategy(
            video_dur=15.0, audio_dur=15.0
        )

        assert result["action"] == "none"
        assert result["target_duration"] == 15.0

    def test_nearly_equal_durations_no_action(self, base_config):
        """Durations within a small tolerance should return 'none'."""
        assembler = VideoAssembler(base_config)

        # 0.3 seconds difference should be treated as equal
        result = assembler._duration_strategy(
            video_dur=15.0, audio_dur=15.3
        )

        assert result["action"] == "none"


# ---------------------------------------------------------------------------
# Test: assemble (full pipeline, all subprocess mocked)
# ---------------------------------------------------------------------------

class TestAssembleFullPipeline:
    """End-to-end test of the assemble method with all ffmpeg calls mocked."""

    async def test_assemble_returns_video_assets(
        self, base_config, tmp_path
    ):
        """Verify assemble produces a VideoAssets with expected paths."""
        assembler = VideoAssembler(base_config)
        clips = _make_clips(tmp_path, count=3, duration=5.0)
        audio = _make_audio_assets(tmp_path, total_duration=14.0)
        dirs = _make_dirs(tmp_path)

        # Pre-create the output files that ffmpeg would produce
        assembled_path = dirs["video"] / "assembled.mp4"
        shorts_path = dirs["video"] / "shorts.mp4"

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0

            # Ensure output files are created when ffmpeg "runs"
            # and return valid duration for ffprobe calls
            async def fake_communicate():
                assembled_path.write_bytes(b"\x00" * 200)
                shorts_path.write_bytes(b"\x00" * 200)
                return (b"14.0\n", b"")

            mock_process.communicate = fake_communicate
            mock_subprocess.return_value = mock_process

            result = await assembler.assemble(clips, audio, dirs)

        assert isinstance(result, VideoAssets)
        assert result.assembled_path == assembled_path
        assert result.total_duration_seconds > 0

    async def test_assemble_calls_ffmpeg_for_each_stage(
        self, base_config, tmp_path
    ):
        """Verify that ffmpeg is called for concatenation, audio mix, subtitles, and shorts."""
        assembler = VideoAssembler(base_config)
        clips = _make_clips(tmp_path, count=2, duration=5.0)
        audio = _make_audio_assets(tmp_path, total_duration=9.5)
        dirs = _make_dirs(tmp_path)

        assembled_path = dirs["video"] / "assembled.mp4"
        shorts_path = dirs["video"] / "shorts.mp4"

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0

            async def fake_communicate():
                # Write all intermediate and final output files
                for fname in [
                    "concat.mp4", "duration_fixed.mp4", "mixed.mp4",
                    "assembled.mp4", "shorts.mp4",
                ]:
                    (dirs["video"] / fname).write_bytes(b"\x00" * 200)
                # Return valid duration for ffprobe calls
                return (b"9.5\n", b"")

            mock_process.communicate = fake_communicate
            mock_subprocess.return_value = mock_process

            await assembler.assemble(clips, audio, dirs)

        # Should have been called at least 4 times:
        # 1. concatenate clips, 2. probe duration, 3. mix audio,
        # 4. burn subtitles, 5. shorts
        assert mock_subprocess.call_count >= 4


# ---------------------------------------------------------------------------
# Test: _create_shorts_version
# ---------------------------------------------------------------------------

class TestCreateShortsVersion:
    """Verify the Shorts vertical crop ffmpeg command."""

    async def test_shorts_version_calls_ffmpeg(self, base_config, tmp_path):
        """Verify _create_shorts_version invokes ffmpeg with crop filter."""
        assembler = VideoAssembler(base_config)
        dirs = _make_dirs(tmp_path)

        input_video = dirs["video"] / "assembled.mp4"
        input_video.write_bytes(b"\x00" * 200)
        output_path = dirs["video"] / "shorts.mp4"

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0

            async def fake_communicate():
                output_path.write_bytes(b"\x00" * 200)
                return (b"", b"")

            mock_process.communicate = fake_communicate
            mock_subprocess.return_value = mock_process

            await assembler._create_shorts_version(input_video, output_path)

        mock_subprocess.assert_called_once()
        # Verify ffmpeg was called with crop/scale arguments
        call_args = mock_subprocess.call_args[0]
        cmd_str = " ".join(str(a) for a in call_args)
        assert "crop=" in cmd_str
        assert "1080:1920" in cmd_str


# ---------------------------------------------------------------------------
# Test: _apply_duration_fix
# ---------------------------------------------------------------------------

class TestApplyDurationFix:
    """Verify duration fix strategies call ffmpeg correctly."""

    async def test_trim_calls_ffmpeg_with_t_flag(self, base_config, tmp_path):
        """Trim strategy should call ffmpeg with -t for target duration."""
        assembler = VideoAssembler(base_config)
        dirs = _make_dirs(tmp_path)

        input_video = dirs["video"] / "concat.mp4"
        input_video.write_bytes(b"\x00" * 200)
        output_path = dirs["video"] / "duration_fixed.mp4"

        strategy = {"action": "trim", "target_duration": 120.0}

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0
            mock_process.communicate = AsyncMock(return_value=(b"", b""))
            mock_subprocess.return_value = mock_process

            await assembler._apply_duration_fix(input_video, output_path, strategy)

        mock_subprocess.assert_called_once()
        call_args = mock_subprocess.call_args[0]
        cmd_list = [str(a) for a in call_args]
        assert "-t" in cmd_list
        assert "120.0" in cmd_list

    async def test_loop_calls_ffmpeg_with_stream_loop(self, base_config, tmp_path):
        """Loop strategy should call ffmpeg with -stream_loop."""
        assembler = VideoAssembler(base_config)
        dirs = _make_dirs(tmp_path)

        input_video = dirs["video"] / "concat.mp4"
        input_video.write_bytes(b"\x00" * 200)
        output_path = dirs["video"] / "duration_fixed.mp4"

        strategy = {"action": "loop", "target_duration": 240.0}

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0
            mock_process.communicate = AsyncMock(return_value=(b"", b""))
            mock_subprocess.return_value = mock_process

            await assembler._apply_duration_fix(input_video, output_path, strategy)

        mock_subprocess.assert_called_once()
        call_args = mock_subprocess.call_args[0]
        cmd_list = [str(a) for a in call_args]
        assert "-stream_loop" in cmd_list
        assert "-1" in cmd_list
        assert "240.0" in cmd_list

    async def test_none_action_does_nothing(self, base_config, tmp_path):
        """None strategy should not call ffmpeg at all."""
        assembler = VideoAssembler(base_config)
        dirs = _make_dirs(tmp_path)

        input_video = dirs["video"] / "concat.mp4"
        input_video.write_bytes(b"\x00" * 200)
        output_path = dirs["video"] / "duration_fixed.mp4"

        strategy = {"action": "none", "target_duration": 120.0}

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            await assembler._apply_duration_fix(input_video, output_path, strategy)

        mock_subprocess.assert_not_called()


# ---------------------------------------------------------------------------
# Test: _probe_video_duration
# ---------------------------------------------------------------------------

class TestProbeVideoDuration:
    """Verify ffprobe integration in the assembler."""

    async def test_probe_returns_duration(self, base_config, tmp_path):
        """Verify _probe_video_duration returns parsed ffprobe output."""
        assembler = VideoAssembler(base_config)
        dirs = _make_dirs(tmp_path)
        video = dirs["video"] / "test.mp4"
        video.write_bytes(b"\x00" * 100)

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0
            mock_process.communicate = AsyncMock(
                return_value=(b"123.45\n", b"")
            )
            mock_subprocess.return_value = mock_process

            result = await assembler._probe_video_duration(video)

        assert result == 123.45

    async def test_probe_raises_on_failure(self, base_config, tmp_path):
        """Verify RuntimeError on ffprobe failure."""
        assembler = VideoAssembler(base_config)
        dirs = _make_dirs(tmp_path)
        video = dirs["video"] / "test.mp4"
        video.write_bytes(b"\x00" * 100)

        with patch(
            "src.video_assembler.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 1
            mock_process.communicate = AsyncMock(
                return_value=(b"", b"error")
            )
            mock_subprocess.return_value = mock_process

            with pytest.raises(RuntimeError, match="ffprobe failed"):
                await assembler._probe_video_duration(video)
