from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from src.config import ChannelConfig, PipelineConfig
from src.models import ThumbnailVariant, VideoScript
from src.thumbnail_generator import ThumbnailGenerator


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_script() -> VideoScript:
    """Build a minimal VideoScript for testing."""
    return VideoScript(
        title="Why CPUs Need Cache Memory",
        description="An exploration of CPU caches.",
        tags=["cpu", "cache"],
        script_segments=[
            {
                "segment_index": 0,
                "narration_text": "Have you ever wondered why your computer feels slow?",
                "visual_description": "Animated CPU chip zooming in",
                "duration_estimate_seconds": 10.0,
            },
        ],
        thumbnail_concept="Glowing CPU chip with visible cache layers",
        thumbnail_text="The Secret Inside",
        estimated_total_duration=10.0,
    )


def _make_channel() -> ChannelConfig:
    """Build a channel config with a thumbnail style."""
    return ChannelConfig(
        name="test_channel",
        niche="technology explainers",
        target_audience="tech enthusiasts 18-35",
        tone="informative",
        thumbnail_style="bold, high-contrast, tech-themed with neon accents",
    )


def _make_dirs(tmp_path: Path) -> dict:
    """Create the directory structure expected by ThumbnailGenerator."""
    dirs = {
        "root": tmp_path,
        "thumbnails": tmp_path / "thumbnails",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


def _create_test_image_bytes(width: int = 1792, height: int = 1024) -> bytes:
    """Create a real PNG image in memory and return its bytes."""
    import io

    img = Image.new("RGB", (width, height), color=(100, 50, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Test: _build_thumbnail_prompt includes concept, style, and title text
# ---------------------------------------------------------------------------

class TestBuildThumbnailPrompt:
    """Verify prompt includes concept text, channel style, and title text."""

    def test_prompt_includes_concept(self, base_config):
        gen = ThumbnailGenerator(base_config)
        concept = "Glowing CPU chip with visible cache layers"
        style = "bold, high-contrast, tech-themed"

        prompt = gen._build_thumbnail_prompt(concept, style, "Secret Inside", variant_index=0)

        assert "Glowing CPU chip" in prompt
        assert "cache layers" in prompt

    def test_prompt_includes_style(self, base_config):
        gen = ThumbnailGenerator(base_config)
        concept = "A robot exploring space"
        style = "cinematic, dramatic lighting"

        prompt = gen._build_thumbnail_prompt(concept, style, "Robot Space", variant_index=0)

        assert "cinematic" in prompt
        assert "dramatic lighting" in prompt

    def test_prompt_includes_title_text(self, base_config):
        gen = ThumbnailGenerator(base_config)
        concept = "A futuristic cityscape"
        style = "neon colors"

        prompt = gen._build_thumbnail_prompt(concept, style, "Future City", variant_index=0)

        assert "FUTURE CITY" in prompt

    def test_prompt_varies_by_variant_index(self, base_config):
        gen = ThumbnailGenerator(base_config)
        concept = "A futuristic cityscape"
        style = "neon colors"

        prompt_0 = gen._build_thumbnail_prompt(concept, style, "Future City", variant_index=0)
        prompt_1 = gen._build_thumbnail_prompt(concept, style, "Future City", variant_index=1)

        # Both should include concept and style
        assert "futuristic cityscape" in prompt_0
        assert "futuristic cityscape" in prompt_1
        # But they should differ (different angle/variant instruction)
        assert prompt_0 != prompt_1

    def test_prompt_is_nonempty_string(self, base_config):
        gen = ThumbnailGenerator(base_config)

        prompt = gen._build_thumbnail_prompt("any concept", "any style", "Any Text", 0)

        assert isinstance(prompt, str)
        assert len(prompt) > 20  # should be a meaningful prompt


# ---------------------------------------------------------------------------
# Test: _save_thumbnail creates a properly sized JPEG
# ---------------------------------------------------------------------------

class TestSaveThumbnail:
    """Test that _save_thumbnail resizes and saves as JPEG."""

    def test_creates_jpeg_file(self, base_config, tmp_path):
        gen = ThumbnailGenerator(base_config)
        image_bytes = _create_test_image_bytes()
        output_path = tmp_path / "thumb_test.jpg"

        gen._save_thumbnail(image_bytes, output_path)

        assert output_path.exists()
        img = Image.open(output_path)
        assert img.format == "JPEG"

    def test_output_is_1280x720(self, base_config, tmp_path):
        gen = ThumbnailGenerator(base_config)
        image_bytes = _create_test_image_bytes()
        output_path = tmp_path / "thumb_size.jpg"

        gen._save_thumbnail(image_bytes, output_path)

        img = Image.open(output_path)
        assert img.size == (1280, 720)


# ---------------------------------------------------------------------------
# Test: _extract_short_title pulls 2-4 impactful words (fallback)
# ---------------------------------------------------------------------------

class TestExtractShortTitle:
    """Verify short title extraction for thumbnail text."""

    def test_removes_pipe_suffix(self):
        result = ThumbnailGenerator._extract_short_title(
            "The Art of Letting Go | 150 Min Sleep Story"
        )
        assert "Sleep Story" not in result
        assert "Letting Go" in result

    def test_removes_dash_suffix(self):
        result = ThumbnailGenerator._extract_short_title(
            "Ancient Rome — A Sleep Story for Deep Rest"
        )
        assert "Sleep Story" not in result

    def test_removes_filler_words(self):
        result = ThumbnailGenerator._extract_short_title(
            "The Secret of the Universe"
        )
        assert "The" not in result.split()
        assert "of" not in result.split()
        assert "Secret" in result
        assert "Universe" in result

    def test_returns_max_4_words(self):
        result = ThumbnailGenerator._extract_short_title(
            "Super Long Title Many Important Words Here Today"
        )
        assert len(result.split()) <= 4


# ---------------------------------------------------------------------------
# Test: generate produces multiple thumbnail variants
# ---------------------------------------------------------------------------

class TestGeneratesMultipleVariants:
    """Verify 2-3 thumbnails are produced by generate()."""

    async def test_generates_multiple_variants(self, base_config, tmp_path):
        gen = ThumbnailGenerator(base_config)
        script = _make_script()
        channel = _make_channel()
        dirs = _make_dirs(tmp_path)

        fake_image_bytes = _create_test_image_bytes()

        with patch.object(
            gen,
            "_generate_base_image",
            new_callable=AsyncMock,
            return_value=fake_image_bytes,
        ) as mock_gen_image:
            result = await gen.generate(script, dirs, channel)

        # Should produce 2-3 variants
        assert len(result) >= 2
        assert len(result) <= 3
        assert all(isinstance(v, ThumbnailVariant) for v in result)

        # Each variant should have a valid path that exists
        for variant in result:
            assert variant.path.exists()
            # Verify it's a valid JPEG
            img = Image.open(variant.path)
            assert img.format == "JPEG"
            assert img.size == (1280, 720)

        # variant_index should be sequential starting from 0
        indices = [v.variant_index for v in result]
        assert indices == list(range(len(result)))

    async def test_generate_calls_base_image_per_variant(
        self, base_config, tmp_path
    ):
        gen = ThumbnailGenerator(base_config)
        script = _make_script()
        channel = _make_channel()
        dirs = _make_dirs(tmp_path)

        fake_image_bytes = _create_test_image_bytes()

        with patch.object(
            gen,
            "_generate_base_image",
            new_callable=AsyncMock,
            return_value=fake_image_bytes,
        ) as mock_gen_image:
            result = await gen.generate(script, dirs, channel)

        # _generate_base_image should be called once per variant
        assert mock_gen_image.call_count == len(result)

    async def test_generate_thumbnails_saved_in_dirs(
        self, base_config, tmp_path
    ):
        gen = ThumbnailGenerator(base_config)
        script = _make_script()
        channel = _make_channel()
        dirs = _make_dirs(tmp_path)

        fake_image_bytes = _create_test_image_bytes()

        with patch.object(
            gen,
            "_generate_base_image",
            new_callable=AsyncMock,
            return_value=fake_image_bytes,
        ):
            result = await gen.generate(script, dirs, channel)

        # All thumbnails should be under the thumbnails directory
        for variant in result:
            assert str(variant.path).startswith(str(dirs["thumbnails"]))
