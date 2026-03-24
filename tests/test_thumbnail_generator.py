from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from PIL import Image

from src.config import ChannelConfig, PipelineConfig
from src.models import ThumbnailVariant, VideoScript
from src.thumbnail_generator import (
    ThumbnailGenerator,
    _load_template_index,
    _save_template_index,
    _DEFAULT_TEMPLATES,
)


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


def _make_channel(
    name: str = "test_channel",
    templates: list | None = None,
    style: str = "bold, high-contrast, tech-themed with neon accents",
) -> ChannelConfig:
    """Build a channel config with optional thumbnail templates."""
    return ChannelConfig(
        name=name,
        niche="technology explainers",
        target_audience="tech enthusiasts 18-35",
        tone="informative",
        thumbnail_style=style,
        thumbnail_templates=templates or [],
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
# Test: _build_thumbnail_prompt includes concept, style, title, and template
# ---------------------------------------------------------------------------

class TestBuildThumbnailPrompt:
    """Verify prompt includes concept, channel style, title text, and composition template."""

    def test_prompt_includes_concept(self, base_config):
        gen = ThumbnailGenerator(base_config)
        concept = "Glowing CPU chip with visible cache layers"
        style = "bold, high-contrast, tech-themed"
        template = "Centered subject with gold border"

        prompt = gen._build_thumbnail_prompt(concept, style, "Secret Inside", template)

        assert "Glowing CPU chip" in prompt
        assert "cache layers" in prompt

    def test_prompt_includes_style(self, base_config):
        gen = ThumbnailGenerator(base_config)
        template = "Split composition"

        prompt = gen._build_thumbnail_prompt(
            "A robot exploring space", "cinematic, dramatic lighting",
            "Robot Space", template,
        )

        assert "cinematic" in prompt
        assert "dramatic lighting" in prompt

    def test_prompt_includes_title_text_uppercased(self, base_config):
        gen = ThumbnailGenerator(base_config)
        template = "Centered subject"

        prompt = gen._build_thumbnail_prompt(
            "A futuristic cityscape", "neon colors", "Future City", template,
        )

        assert "FUTURE CITY" in prompt

    def test_prompt_includes_composition_template(self, base_config):
        gen = ThumbnailGenerator(base_config)
        template = "Bird's-eye atmospheric scene, subject small in vast navy landscape"

        prompt = gen._build_thumbnail_prompt(
            "Ancient ruins", "dark navy", "Lost City", template,
        )

        assert "Bird's-eye atmospheric scene" in prompt
        assert "Composition:" in prompt

    def test_prompt_is_nonempty_string(self, base_config):
        gen = ThumbnailGenerator(base_config)

        prompt = gen._build_thumbnail_prompt("any concept", "any style", "Any Text", "any template")

        assert isinstance(prompt, str)
        assert len(prompt) > 20


# ---------------------------------------------------------------------------
# Test: Template rotation (index load/save)
# ---------------------------------------------------------------------------

class TestTemplateRotation:
    """Verify the template index persists and rotates correctly."""

    def test_load_returns_0_when_no_file(self, tmp_path):
        idx = _load_template_index(tmp_path, "test_channel")
        assert idx == 0

    def test_save_and_load_roundtrip(self, tmp_path):
        _save_template_index(tmp_path, "test_channel", 2)
        idx = _load_template_index(tmp_path, "test_channel")
        assert idx == 2

    def test_increments_correctly(self, tmp_path):
        for expected in range(5):
            idx = _load_template_index(tmp_path, "test_channel")
            assert idx == expected
            _save_template_index(tmp_path, "test_channel", idx + 1)

    def test_stores_in_channel_subdirectory(self, tmp_path):
        _save_template_index(tmp_path, "horror_sleep", 3)
        path = tmp_path / "horror_sleep" / "_last_template_idx.json"
        assert path.exists()
        assert json.loads(path.read_text()) == 3

    def test_different_channels_independent(self, tmp_path):
        _save_template_index(tmp_path, "horror_sleep", 5)
        _save_template_index(tmp_path, "science_sleep", 2)
        assert _load_template_index(tmp_path, "horror_sleep") == 5
        assert _load_template_index(tmp_path, "science_sleep") == 2

    def test_load_handles_corrupt_json(self, tmp_path):
        path = tmp_path / "broken_channel" / "_last_template_idx.json"
        path.parent.mkdir(parents=True)
        path.write_text("not valid json {{{")
        assert _load_template_index(tmp_path, "broken_channel") == 0

    def test_wraps_around_modulo(self, tmp_path):
        """Template selection wraps via modulo — index can exceed template count."""
        _save_template_index(tmp_path, "test_channel", 7)
        idx = _load_template_index(tmp_path, "test_channel")
        templates = ["A", "B", "C", "D"]
        selected = templates[idx % len(templates)]
        assert selected == "D"  # 7 % 4 = 3 → templates[3]


# ---------------------------------------------------------------------------
# Test: generate() uses channel templates and rotates
# ---------------------------------------------------------------------------

class TestGenerateUsesTemplates:
    """Verify generate() picks the right template and advances the index."""

    async def test_uses_channel_templates_not_defaults(self, base_config, tmp_path):
        base_config.output_dir = tmp_path / "output"
        gen = ThumbnailGenerator(base_config)
        script = _make_script()
        channel = _make_channel(templates=[
            "Template Alpha",
            "Template Beta",
            "Template Gamma",
            "Template Delta",
        ])
        dirs = _make_dirs(tmp_path)
        fake_image_bytes = _create_test_image_bytes()

        with patch.object(
            gen, "_generate_base_image",
            new_callable=AsyncMock, return_value=fake_image_bytes,
        ) as mock_gen:
            await gen.generate(script, dirs, channel)

        # All 3 calls should use "Template Alpha" (index starts at 0)
        for call in mock_gen.call_args_list:
            assert call[0][3] == "Template Alpha"  # 4th positional arg is template

    async def test_falls_back_to_default_templates(self, base_config, tmp_path):
        base_config.output_dir = tmp_path / "output"
        gen = ThumbnailGenerator(base_config)
        script = _make_script()
        channel = _make_channel(templates=[])  # No channel templates
        dirs = _make_dirs(tmp_path)
        fake_image_bytes = _create_test_image_bytes()

        with patch.object(
            gen, "_generate_base_image",
            new_callable=AsyncMock, return_value=fake_image_bytes,
        ) as mock_gen:
            await gen.generate(script, dirs, channel)

        # Should use default template at index 0
        for call in mock_gen.call_args_list:
            assert call[0][3] == _DEFAULT_TEMPLATES[0]

    async def test_advances_template_index_after_generate(self, base_config, tmp_path):
        base_config.output_dir = tmp_path / "output"
        gen = ThumbnailGenerator(base_config)
        script = _make_script()
        channel = _make_channel(templates=[
            "Template A", "Template B", "Template C", "Template D",
        ])
        dirs = _make_dirs(tmp_path)
        fake_image_bytes = _create_test_image_bytes()

        # Run generate twice
        for expected_template in ["Template A", "Template B"]:
            with patch.object(
                gen, "_generate_base_image",
                new_callable=AsyncMock, return_value=fake_image_bytes,
            ) as mock_gen:
                await gen.generate(script, dirs, channel)

            # Verify the expected template was used
            for call in mock_gen.call_args_list:
                assert call[0][3] == expected_template

    async def test_all_variants_use_same_template(self, base_config, tmp_path):
        """All 3 variants in one video should use the same composition template."""
        base_config.output_dir = tmp_path / "output"
        gen = ThumbnailGenerator(base_config)
        script = _make_script()
        channel = _make_channel(templates=[
            "Template A", "Template B", "Template C", "Template D",
        ])
        dirs = _make_dirs(tmp_path)
        fake_image_bytes = _create_test_image_bytes()

        with patch.object(
            gen, "_generate_base_image",
            new_callable=AsyncMock, return_value=fake_image_bytes,
        ) as mock_gen:
            await gen.generate(script, dirs, channel)

        templates_used = [call[0][3] for call in mock_gen.call_args_list]
        assert len(set(templates_used)) == 1  # All same template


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
    """Verify 3 thumbnails are produced by generate()."""

    async def test_generates_3_variants(self, base_config, tmp_path):
        base_config.output_dir = tmp_path / "output"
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

        assert len(result) == 3
        assert all(isinstance(v, ThumbnailVariant) for v in result)

        for variant in result:
            assert variant.path.exists()
            img = Image.open(variant.path)
            assert img.format == "JPEG"
            assert img.size == (1280, 720)

        indices = [v.variant_index for v in result]
        assert indices == [0, 1, 2]

    async def test_generate_calls_base_image_3_times(self, base_config, tmp_path):
        base_config.output_dir = tmp_path / "output"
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
            await gen.generate(script, dirs, channel)

        assert mock_gen_image.call_count == 3

    async def test_thumbnails_saved_in_thumbnails_dir(self, base_config, tmp_path):
        base_config.output_dir = tmp_path / "output"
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

        for variant in result:
            assert str(variant.path).startswith(str(dirs["thumbnails"]))


# ---------------------------------------------------------------------------
# Test: Default templates are brand-consistent
# ---------------------------------------------------------------------------

class TestDefaultTemplates:
    """Verify fallback templates match the Midnight Universe brand."""

    def test_default_templates_exist(self):
        assert len(_DEFAULT_TEMPLATES) == 4

    def test_default_templates_mention_brand_elements(self):
        all_text = " ".join(_DEFAULT_TEMPLATES).lower()
        assert "navy" in all_text
        assert "gold" in all_text
        assert "cream" in all_text
        assert "crescent moon" in all_text or "stars" in all_text
