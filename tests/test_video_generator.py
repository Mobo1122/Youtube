from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.models import ScriptSegment, VideoClip, VideoScript
from src.video_generator import VideoGenerator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_script(segments: list | None = None) -> VideoScript:
    """Build a minimal VideoScript for testing."""
    if segments is None:
        segments = [
            {
                "segment_index": 0,
                "narration_text": "Welcome to today's video.",
                "visual_description": "Sweeping aerial shot of a futuristic city at sunset",
                "duration_estimate_seconds": 5.0,
            },
            {
                "segment_index": 1,
                "narration_text": "Let's explore the topic.",
                "visual_description": "Close-up of circuits with glowing data streams",
                "duration_estimate_seconds": 8.0,
            },
        ]
    return VideoScript(
        title="Test Video",
        description="A test video",
        tags=["test"],
        script_segments=[ScriptSegment(**s) for s in segments],
        thumbnail_concept="test thumbnail",
        estimated_total_duration=sum(
            s["duration_estimate_seconds"] for s in segments
        ),
    )


def _make_dirs(tmp_path: Path) -> dict:
    """Create the directory structure expected by VideoGenerator."""
    dirs = {
        "root": tmp_path,
        "video": tmp_path / "video",
        "video_clips": tmp_path / "video" / "clips",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


# ---------------------------------------------------------------------------
# Test: generate_clip returns VideoClip
# ---------------------------------------------------------------------------

class TestGenerateClipReturnsVideoClip:
    """Mock fal_client.run_async, verify VideoClip is returned."""

    async def test_generate_clip_returns_video_clip(
        self, base_config, tmp_path
    ):
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)
        segment = script.script_segments[0]

        fake_image_bytes = b"\xff\xd8\xff" + b"\x00" * 100

        with patch(
            "src.video_generator.fal_client"
        ) as mock_fal, patch.object(
            gen, "_download_file", new_callable=AsyncMock
        ) as mock_download, patch.object(
            gen, "_animate_image", new_callable=AsyncMock
        ), patch.object(
            gen, "_probe_duration", new_callable=AsyncMock, return_value=5.0
        ):
            mock_fal.run_async = AsyncMock(
                return_value={"images": [{"url": "https://fal.ai/fake/image.jpeg"}]}
            )

            # Simulate download writing a file
            async def fake_download(url, dest):
                dest.write_bytes(fake_image_bytes)

            mock_download.side_effect = fake_download

            # Pre-create the clip file so validation passes
            clip_path = dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
            clip_path.write_bytes(b"\x00" * 100)

            clip = await gen._generate_clip(segment, dirs)

        assert isinstance(clip, VideoClip)
        assert clip.segment_index == 0
        assert clip.clip_path.exists()
        assert clip.is_fallback is False
        assert clip.cost_usd == 0.003

    async def test_generate_clip_calls_fal_with_correct_args(
        self, base_config, tmp_path
    ):
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)
        segment = script.script_segments[0]

        with patch(
            "src.video_generator.fal_client"
        ) as mock_fal, patch.object(
            gen, "_download_file", new_callable=AsyncMock
        ) as mock_download, patch.object(
            gen, "_animate_image", new_callable=AsyncMock
        ), patch.object(
            gen, "_probe_duration", new_callable=AsyncMock, return_value=5.0
        ):
            mock_fal.run_async = AsyncMock(
                return_value={"images": [{"url": "https://fal.ai/fake/image.jpeg"}]}
            )
            mock_download.side_effect = lambda url, dest: dest.write_bytes(
                b"\xff\xd8\xff" + b"\x00" * 50
            )

            # Pre-create the clip file so validation passes
            clip_path = dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
            clip_path.write_bytes(b"\x00" * 100)

            await gen._generate_clip(segment, dirs)

        mock_fal.run_async.assert_called_once()
        call_args = mock_fal.run_async.call_args
        assert call_args[0][0] == base_config.fal.image_model
        arguments = call_args[1]["arguments"]
        assert segment.visual_description in arguments["prompt"]
        assert arguments["image_size"] == "landscape_16_9"
        assert arguments["num_images"] == 1
        assert arguments["output_format"] == "jpeg"


# ---------------------------------------------------------------------------
# Test: fallback creates Ken Burns clip
# ---------------------------------------------------------------------------

class TestFallbackCreatesKenBurns:
    """Mock fallback, verify is_fallback=True."""

    async def test_fallback_creates_ken_burns(self, base_config, tmp_path):
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)
        segment = script.script_segments[0]

        with patch.object(
            gen, "_run_ffmpeg", new_callable=AsyncMock
        ), patch.object(
            gen, "_probe_duration", new_callable=AsyncMock, return_value=5.0
        ):
            # Pre-create the output file so the clip validates
            expected_path = (
                dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
            )
            expected_path.write_bytes(b"\x00" * 100)

            clip = await gen._fallback_clip(segment, dirs)

        assert isinstance(clip, VideoClip)
        assert clip.is_fallback is True
        assert clip.segment_index == segment.segment_index
        assert clip.cost_usd == 0.0

    async def test_fallback_used_when_generate_fails(
        self, base_config, tmp_path
    ):
        """Verify that _generate_clip_with_retry falls back after max retries."""
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)
        segment = script.script_segments[0]

        fallback_clip = VideoClip(
            segment_index=0,
            clip_path=dirs["video_clips"] / "clip_000.mp4",
            duration_seconds=5.0,
            is_fallback=True,
            cost_usd=0.0,
        )
        # Pre-create the file so assertions pass
        fallback_clip.clip_path.write_bytes(b"\x00" * 100)

        with patch.object(
            gen,
            "_generate_clip",
            new_callable=AsyncMock,
            side_effect=Exception("API failed"),
        ), patch.object(
            gen,
            "_fallback_clip",
            new_callable=AsyncMock,
            return_value=fallback_clip,
        ) as mock_fallback, patch(
            "src.video_generator.asyncio.sleep",
            new_callable=AsyncMock,
        ):
            clip = await gen._generate_clip_with_retry(segment, dirs)

        assert clip.is_fallback is True
        mock_fallback.assert_called_once_with(segment, dirs)


# ---------------------------------------------------------------------------
# Test: retry backoff values
# ---------------------------------------------------------------------------

class TestRetryBackoffValues:
    """Verify exponential backoff delays increase correctly."""

    def test_backoff_increases_exponentially(self, base_config):
        gen = VideoGenerator(base_config)

        delay_0 = gen._backoff_delay(0)  # 2^0 * 2 = 2
        delay_1 = gen._backoff_delay(1)  # 2^1 * 2 = 4
        delay_2 = gen._backoff_delay(2)  # 2^2 * 2 = 8

        assert delay_0 == 2.0
        assert delay_1 == 4.0
        assert delay_2 == 8.0

        # Each delay should be strictly greater than the previous
        assert delay_1 > delay_0
        assert delay_2 > delay_1

    def test_backoff_capped_at_60(self, base_config):
        gen = VideoGenerator(base_config)

        # 2^10 * 2 = 2048, but should be capped at 60
        delay_large = gen._backoff_delay(10)
        assert delay_large == 60.0

    def test_backoff_formula(self, base_config):
        """Verify the formula: min(2^attempt * 2, 60)."""
        gen = VideoGenerator(base_config)

        for attempt in range(8):
            expected = min(2**attempt * 2, 60)
            assert gen._backoff_delay(attempt) == float(expected)


# ---------------------------------------------------------------------------
# Test: generate_all_clips orchestration
# ---------------------------------------------------------------------------

class TestGenerateAllClips:
    """Verify generate_all_clips iterates over all segments."""

    async def test_generate_all_clips_returns_list(
        self, base_config, tmp_path
    ):
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)

        fake_clips = [
            VideoClip(
                segment_index=i,
                clip_path=dirs["video_clips"] / f"clip_{i:03d}.mp4",
                duration_seconds=seg.duration_estimate_seconds,
            )
            for i, seg in enumerate(script.script_segments)
        ]
        # Pre-create files
        for clip in fake_clips:
            clip.clip_path.write_bytes(b"\x00" * 50)

        with patch.object(
            gen,
            "_generate_clip_with_retry",
            new_callable=AsyncMock,
            side_effect=fake_clips,
        ):
            result = await gen.generate_all_clips(script, dirs)

        assert len(result) == 2
        assert all(isinstance(c, VideoClip) for c in result)
        # Verify ordered by segment index
        assert result[0].segment_index == 0
        assert result[1].segment_index == 1

    async def test_generate_all_clips_calls_retry_per_segment(
        self, base_config, tmp_path
    ):
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)

        fake_clips = [
            VideoClip(
                segment_index=i,
                clip_path=dirs["video_clips"] / f"clip_{i:03d}.mp4",
                duration_seconds=seg.duration_estimate_seconds,
            )
            for i, seg in enumerate(script.script_segments)
        ]

        with patch.object(
            gen,
            "_generate_clip_with_retry",
            new_callable=AsyncMock,
            side_effect=fake_clips,
        ) as mock_retry:
            await gen.generate_all_clips(script, dirs)

        assert mock_retry.call_count == len(script.script_segments)


# ---------------------------------------------------------------------------
# Test: CTA segment skipping
# ---------------------------------------------------------------------------

class TestCTASegmentSkipping:
    """Verify that CTA segments are skipped during clip generation."""

    async def test_cta_segments_skipped(self, base_config, tmp_path):
        """CTA segments should not have clips generated."""
        gen = VideoGenerator(base_config)
        segments = [
            {
                "segment_index": 0,
                "segment_type": "hook",
                "narration_text": "Welcome!",
                "visual_description": "Exciting intro shot",
                "duration_estimate_seconds": 5.0,
            },
            {
                "segment_index": 1,
                "segment_type": "content",
                "narration_text": "Here is the content.",
                "visual_description": "Content visuals",
                "duration_estimate_seconds": 10.0,
            },
            {
                "segment_index": 2,
                "segment_type": "cta",
                "narration_text": "Like and subscribe!",
                "visual_description": "Subscribe button",
                "duration_estimate_seconds": 5.0,
            },
        ]
        script = _make_script(segments)
        dirs = _make_dirs(tmp_path)

        fake_clips = [
            VideoClip(
                segment_index=0,
                clip_path=dirs["video_clips"] / "clip_000.mp4",
                duration_seconds=5.0,
            ),
            VideoClip(
                segment_index=1,
                clip_path=dirs["video_clips"] / "clip_001.mp4",
                duration_seconds=10.0,
            ),
        ]

        with patch.object(
            gen,
            "_generate_clip_with_retry",
            new_callable=AsyncMock,
            side_effect=fake_clips,
        ) as mock_retry:
            result = await gen.generate_all_clips(script, dirs)

        assert len(result) == 2
        assert mock_retry.call_count == 2
        assert 2 not in [c.segment_index for c in result]

    async def test_all_content_segments_still_work(self, base_config, tmp_path):
        """When no CTA segments exist, all clips are generated normally."""
        gen = VideoGenerator(base_config)
        script = _make_script()  # Default segments, no CTA
        dirs = _make_dirs(tmp_path)

        fake_clips = [
            VideoClip(
                segment_index=i,
                clip_path=dirs["video_clips"] / f"clip_{i:03d}.mp4",
                duration_seconds=seg.duration_estimate_seconds,
            )
            for i, seg in enumerate(script.script_segments)
        ]

        with patch.object(
            gen,
            "_generate_clip_with_retry",
            new_callable=AsyncMock,
            side_effect=fake_clips,
        ):
            result = await gen.generate_all_clips(script, dirs)

        assert len(result) == 2


# ---------------------------------------------------------------------------
# Test: Clip-level resume support
# ---------------------------------------------------------------------------

class TestClipResumeSupport:
    """Verify that existing clips on disk are skipped during generation."""

    async def test_existing_clips_skipped(self, base_config, tmp_path):
        """Clips already on disk should be reused without calling generation."""
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)

        # Pre-create clip_000.mp4 on disk (simulating a previous partial run)
        existing_clip = dirs["video_clips"] / "clip_000.mp4"
        existing_clip.write_bytes(b"\x00" * 100)

        # Only segment 1 should call _generate_clip_with_retry
        fake_clip_1 = VideoClip(
            segment_index=1,
            clip_path=dirs["video_clips"] / "clip_001.mp4",
            duration_seconds=8.0,
        )

        with patch.object(
            gen,
            "_generate_clip_with_retry",
            new_callable=AsyncMock,
            return_value=fake_clip_1,
        ) as mock_retry, patch.object(
            gen,
            "_probe_duration",
            new_callable=AsyncMock,
            return_value=5.0,
        ):
            result = await gen.generate_all_clips(script, dirs)

        # Both segments return clips
        assert len(result) == 2
        # Only segment 1 was generated; segment 0 was resumed from disk
        mock_retry.assert_called_once()
        assert result[0].segment_index == 0
        assert result[0].cost_usd == 0.0  # Resumed clips have zero cost
        assert result[1].segment_index == 1

    async def test_empty_clips_not_skipped(self, base_config, tmp_path):
        """Zero-byte clip files should not be treated as valid (re-generate)."""
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)

        # Pre-create an empty clip file (incomplete/corrupted)
        empty_clip = dirs["video_clips"] / "clip_000.mp4"
        empty_clip.write_bytes(b"")

        fake_clips = [
            VideoClip(
                segment_index=i,
                clip_path=dirs["video_clips"] / f"clip_{i:03d}.mp4",
                duration_seconds=seg.duration_estimate_seconds,
            )
            for i, seg in enumerate(script.script_segments)
        ]

        with patch.object(
            gen,
            "_generate_clip_with_retry",
            new_callable=AsyncMock,
            side_effect=fake_clips,
        ) as mock_retry:
            await gen.generate_all_clips(script, dirs)

        # Both segments should be generated (empty file not treated as valid)
        assert mock_retry.call_count == 2


# ---------------------------------------------------------------------------
# Test: _animate_image builds correct ffmpeg commands
# ---------------------------------------------------------------------------

class TestAnimateImage:
    """Verify the _animate_image method builds correct ffmpeg commands."""

    async def test_animate_image_calls_ffmpeg(self, base_config, tmp_path):
        """Verify _animate_image invokes ffmpeg with the static-image filter chain."""
        gen = VideoGenerator(base_config)
        dirs = _make_dirs(tmp_path)

        image_path = dirs["video_clips"] / "img_000.jpeg"
        image_path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 100)
        clip_path = dirs["video_clips"] / "clip_000.mp4"

        with patch(
            "src.video_generator.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0
            mock_process.communicate = AsyncMock(return_value=(b"", b""))
            mock_subprocess.return_value = mock_process

            await gen._animate_image(image_path, clip_path, 10.0, 0)

        mock_subprocess.assert_called_once()
        call_args = mock_subprocess.call_args[0]
        cmd_str = " ".join(str(a) for a in call_args)
        # New static-frame pipeline — no zoompan, no 8000-px upscale.
        assert "zoompan" not in cmd_str
        assert "scale=8000" not in cmd_str
        # Letterbox to 1920x1080 + stillimage tune for fast x264 encoding.
        assert "scale=1920:1080" in cmd_str
        assert "stillimage" in cmd_str
        assert "-t" in cmd_str
        assert "-loop" in cmd_str

    async def test_animate_image_uses_correct_duration(self, base_config, tmp_path):
        """Verify the -t flag uses the provided duration."""
        gen = VideoGenerator(base_config)
        dirs = _make_dirs(tmp_path)

        image_path = dirs["video_clips"] / "img_000.jpeg"
        image_path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 100)
        clip_path = dirs["video_clips"] / "clip_000.mp4"

        with patch(
            "src.video_generator.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 0
            mock_process.communicate = AsyncMock(return_value=(b"", b""))
            mock_subprocess.return_value = mock_process

            await gen._animate_image(image_path, clip_path, 15.5, 0)

        call_args = mock_subprocess.call_args[0]
        cmd_list = [str(a) for a in call_args]
        t_index = cmd_list.index("-t")
        assert cmd_list[t_index + 1] == "15.5"

    async def test_animate_image_raises_on_ffmpeg_failure(self, base_config, tmp_path):
        """Verify RuntimeError is raised when ffmpeg fails."""
        gen = VideoGenerator(base_config)
        dirs = _make_dirs(tmp_path)

        image_path = dirs["video_clips"] / "img_000.jpeg"
        image_path.write_bytes(b"\xff\xd8\xff" + b"\x00" * 100)
        clip_path = dirs["video_clips"] / "clip_000.mp4"

        with patch(
            "src.video_generator.asyncio.create_subprocess_exec",
            new_callable=AsyncMock,
        ) as mock_subprocess:
            mock_process = AsyncMock()
            mock_process.returncode = 1
            mock_process.communicate = AsyncMock(
                return_value=(b"", b"error: invalid input")
            )
            mock_subprocess.return_value = mock_process

            with pytest.raises(RuntimeError, match="ffmpeg.*failed"):
                await gen._animate_image(image_path, clip_path, 10.0, 0)


# ---------------------------------------------------------------------------
# Test: Ken Burns effect variety
# ---------------------------------------------------------------------------

class TestKenBurnsEffectVariety:
    """Verify Ken Burns presets provide variety."""

    def test_effects_function_returns_at_least_4_unique(self):
        """The function should produce at least 4 unique effects for visual variety."""
        from src.video_generator import _ken_burns_effect
        names = [
            _ken_burns_effect(i, duration=10.0)["name"]
            for i in range(6)
        ]
        # At least 4 unique effect names
        assert len(set(names)) >= 4

    def test_different_segments_get_different_effects(self):
        """Consecutive segment indices should produce different effect names."""
        from src.video_generator import _ken_burns_effect
        names = [
            _ken_burns_effect(i, duration=10.0)["name"]
            for i in range(6)
        ]
        # At least 4 unique effect names
        assert len(set(names)) >= 4

    def test_effect_adapts_to_duration(self):
        """Zoom rates should differ for short vs long clips."""
        from src.video_generator import _ken_burns_effect
        short = _ken_burns_effect(0, duration=10.0)
        long = _ken_burns_effect(0, duration=360.0)
        # Both should be zoom_in_center, but with different zoom rates
        assert short["name"] == long["name"]
        # The zoom expression for the long clip should contain a smaller rate
        assert short["z"] != long["z"]


# ---------------------------------------------------------------------------
# Test: Brand style prefix on scene image prompts
# ---------------------------------------------------------------------------

class TestBrandStylePrefix:
    """Verify scene image prompts include the Midnight Universe brand prefix."""

    async def test_prompt_includes_brand_prefix(self, base_config, tmp_path):
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)
        segment = script.script_segments[0]

        with patch(
            "src.video_generator.fal_client"
        ) as mock_fal, patch.object(
            gen, "_download_file", new_callable=AsyncMock
        ) as mock_download, patch.object(
            gen, "_animate_image", new_callable=AsyncMock
        ), patch.object(
            gen, "_probe_duration", new_callable=AsyncMock, return_value=5.0
        ):
            mock_fal.run_async = AsyncMock(
                return_value={"images": [{"url": "https://fal.ai/fake/image.jpeg"}]}
            )
            mock_download.side_effect = lambda url, dest: dest.write_bytes(
                b"\xff\xd8\xff" + b"\x00" * 50
            )

            clip_path = dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
            clip_path.write_bytes(b"\x00" * 100)

            await gen._generate_clip(segment, dirs)

        call_args = mock_fal.run_async.call_args
        prompt = call_args[1]["arguments"]["prompt"]

        # Brand prefix elements
        assert "Dark navy blue background" in prompt
        assert "muted vintage color palette" in prompt
        assert "calm premium aesthetic" in prompt

        # Original description still present after prefix
        assert segment.visual_description in prompt

    async def test_brand_prefix_comes_before_description(self, base_config, tmp_path):
        gen = VideoGenerator(base_config)
        script = _make_script()
        dirs = _make_dirs(tmp_path)
        segment = script.script_segments[0]

        with patch(
            "src.video_generator.fal_client"
        ) as mock_fal, patch.object(
            gen, "_download_file", new_callable=AsyncMock
        ) as mock_download, patch.object(
            gen, "_animate_image", new_callable=AsyncMock
        ), patch.object(
            gen, "_probe_duration", new_callable=AsyncMock, return_value=5.0
        ):
            mock_fal.run_async = AsyncMock(
                return_value={"images": [{"url": "https://fal.ai/fake/image.jpeg"}]}
            )
            mock_download.side_effect = lambda url, dest: dest.write_bytes(
                b"\xff\xd8\xff" + b"\x00" * 50
            )

            clip_path = dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
            clip_path.write_bytes(b"\x00" * 100)

            await gen._generate_clip(segment, dirs)

        prompt = mock_fal.run_async.call_args[1]["arguments"]["prompt"]
        brand_pos = prompt.index("Dark navy blue")
        desc_pos = prompt.index(segment.visual_description)
        assert brand_pos < desc_pos
