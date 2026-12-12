from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from src.config import ChannelConfig
from src.models import TopicIdea, VideoScript
from src.script_generator import ScriptGenerator


class TestBuildScriptPrompt:
    def test_build_script_prompt(self, base_config, sample_channel):
        """Ensures niche, topic, and duration appear in the prompt."""
        gen = ScriptGenerator(base_config)
        topic = "Why CPUs Need Cache Memory"
        prompt = gen._build_script_prompt(topic, sample_channel)

        assert sample_channel.niche in prompt
        assert topic in prompt
        assert str(sample_channel.video_length_minutes) in prompt

    def test_prompt_requests_thumbnail_text(self, base_config, sample_channel):
        """Prompt should ask for thumbnail_text field."""
        gen = ScriptGenerator(base_config)
        prompt = gen._build_script_prompt("Test Topic", sample_channel)

        assert "thumbnail_text" in prompt


class TestBuildTopicsPrompt:
    def test_build_topics_prompt(self, base_config, sample_channel):
        """Ensures count and niche appear in the prompt."""
        gen = ScriptGenerator(base_config)
        count = 15
        prompt = gen._build_topics_prompt(sample_channel, count=count)

        assert str(count) in prompt
        assert sample_channel.niche in prompt


class TestGenerateScript:
    @pytest.mark.asyncio
    async def test_generate_script_parses_response(
        self, base_config, sample_channel, sample_script_dict
    ):
        """Mock _call_anthropic, verify returns VideoScript."""
        gen = ScriptGenerator(base_config)

        mock_response = json.dumps(sample_script_dict)

        with patch.object(
            gen, "_call_anthropic", new_callable=AsyncMock, return_value=mock_response
        ):
            result = await gen.generate_script(
                "Why CPUs Need Cache Memory", sample_channel
            )

        assert isinstance(result, VideoScript)
        assert result.title == sample_script_dict["title"]
        assert result.description == sample_script_dict["description"]
        assert result.tags == sample_script_dict["tags"]
        assert len(result.script_segments) == len(sample_script_dict["script_segments"])
        assert result.estimated_total_duration == sample_script_dict["estimated_total_duration"]


class TestGenerateTopics:
    @pytest.mark.asyncio
    async def test_generate_topics_returns_list(self, base_config, sample_channel):
        """Mock API, verify returns list[TopicIdea]."""
        gen = ScriptGenerator(base_config)

        mock_topics = [
            {
                "rank": 1,
                "topic": "Why SSDs Are Replacing Hard Drives",
                "hook": "Your hard drive is lying to you about speed",
                "estimated_views_potential": "high",
            },
            {
                "rank": 2,
                "topic": "How WiFi Actually Works",
                "hook": "The invisible waves controlling your life",
                "estimated_views_potential": "medium",
            },
        ]
        with patch.object(
            gen, "_call_anthropic_with_tool", new_callable=AsyncMock,
            return_value={"topics": mock_topics},
        ):
            result = await gen.generate_topics(sample_channel, count=2)

        assert isinstance(result, list)
        assert len(result) == 2
        assert all(isinstance(t, TopicIdea) for t in result)
        assert result[0].rank == 1
        assert result[0].topic == "Why SSDs Are Replacing Hard Drives"
        assert result[1].estimated_views_potential == "medium"


# ---------------------------------------------------------------------------
# Test: Long-form multi-call script generation
# ---------------------------------------------------------------------------

@pytest.fixture
def sleep_channel():
    return ChannelConfig(
        name="history_sleep",
        niche="history and civilizations",
        target_audience="adults seeking calming historical narratives",
        tone="calm, storytelling, atmospheric",
        video_length_minutes=150,
        voice_id="test-voice",
        music_style="soft ambient",
    )


class TestGenerateLongScript:
    """Verify multi-call generation for long-form sleep stories."""

    @pytest.mark.asyncio
    async def test_routes_to_long_script_for_long_videos(
        self, base_config, sleep_channel
    ):
        """Videos >30 min should use _generate_long_script."""
        gen = ScriptGenerator(base_config)

        with patch.object(
            gen, "_generate_long_script", new_callable=AsyncMock
        ) as mock_long:
            mock_long.return_value = VideoScript(
                title="Test",
                description="Test",
                tags=["test"],
                script_segments=[],
                thumbnail_concept="test",
                estimated_total_duration=9000.0,
            )
            await gen.generate_script("Test Topic", sleep_channel)

        mock_long.assert_called_once_with("Test Topic", sleep_channel)

    @pytest.mark.asyncio
    async def test_short_videos_use_single_call(
        self, base_config, sample_channel, sample_script_dict
    ):
        """Videos <=30 min should NOT use _generate_long_script."""
        gen = ScriptGenerator(base_config)

        with patch.object(
            gen, "_generate_long_script", new_callable=AsyncMock
        ) as mock_long, patch.object(
            gen, "_call_anthropic", new_callable=AsyncMock,
            return_value=json.dumps(sample_script_dict),
        ):
            await gen.generate_script("Test Topic", sample_channel)

        mock_long.assert_not_called()

    @pytest.mark.asyncio
    async def test_long_script_calls_anthropic_multiple_times(
        self, base_config, sleep_channel
    ):
        """Long script should call API: 1 outline + N act batches."""
        # Fixture acts are a few words long; keep length top-ups out of this test.
        base_config.narration_wpm = 0  # no word target
        gen = ScriptGenerator(base_config)

        outline_dict = {
            "title": "The Fall of Rome",
            "description": "A sleep story about ancient Rome",
            "tags": ["sleep", "history", "rome"],
            "thumbnail_concept": "Ancient Roman ruins at sunset",
            "thumbnail_text": "ROME",
            "acts": [
                {"act_number": 1, "title": "Act 1", "summary": "The beginning", "target_minutes": 50},
                {"act_number": 2, "title": "Act 2", "summary": "The middle", "target_minutes": 50},
                {"act_number": 3, "title": "Act 3", "summary": "The end", "target_minutes": 50},
            ],
        }

        act_dict = {
            "segments": [
                {
                    "segment_index": 0,
                    "segment_type": "content",
                    "narration_text": "Long ago, in the heart of an ancient empire...",
                    "visual_description": "Sweeping view of ancient Roman forum at dusk",
                    "duration_estimate_seconds": 300.0,
                },
                {
                    "segment_index": 1,
                    "segment_type": "content",
                    "narration_text": "The marble columns stood tall against the sky...",
                    "visual_description": "Close-up of marble columns with golden light",
                    "duration_estimate_seconds": 300.0,
                },
            ],
        }

        call_count = 0

        import copy

        async def mock_tool(prompt, tool_name, schema, tool_description=""):
            nonlocal call_count
            call_count += 1
            # Return a fresh deep-copy each call so renumbering doesn't alias
            # the same dict objects across acts.
            if tool_name == "submit_story_outline":
                return copy.deepcopy(outline_dict)
            return copy.deepcopy(act_dict)

        with patch.object(gen, "_call_anthropic_with_tool", side_effect=mock_tool):
            result = await gen.generate_script("The Fall of Rome", sleep_channel)

        assert isinstance(result, VideoScript)
        # 1 outline call + 3 act calls = 4 total
        assert call_count == 4
        # 3 acts × 2 segments + 1 CTA = 7 segments
        assert len(result.script_segments) == 7
        # Indices should be renumbered sequentially
        indices = [s.segment_index for s in result.script_segments]
        assert indices == [0, 1, 2, 3, 4, 5, 6]
        # Last segment should be CTA
        assert result.script_segments[-1].segment_type == "cta"
        # First segment should be hook (act 1)
        assert result.script_segments[0].segment_type == "hook"

    @pytest.mark.asyncio
    async def test_long_script_has_correct_metadata(
        self, base_config, sleep_channel
    ):
        """Long script should carry title/description/tags from outline."""
        gen = ScriptGenerator(base_config)

        outline_dict = {
            "title": "Journey Through Ancient Egypt",
            "description": "A calming exploration of the Nile",
            "tags": ["egypt", "sleep", "history"],
            "thumbnail_concept": "Pyramids under moonlight",
            "thumbnail_text": "EGYPT",
            "acts": [
                {"act_number": 1, "title": "Act 1", "summary": "The Nile", "target_minutes": 150},
            ],
        }

        act_dict = {
            "segments": [
                {
                    "segment_index": 0,
                    "segment_type": "content",
                    "narration_text": "The warm desert wind...",
                    "visual_description": "Golden sand dunes at sunset",
                    "duration_estimate_seconds": 300.0,
                },
            ],
        }

        async def mock_tool(prompt, tool_name, schema, tool_description=""):
            return outline_dict if tool_name == "submit_story_outline" else act_dict

        with patch.object(
            gen, "_call_anthropic_with_tool", side_effect=mock_tool,
        ):
            result = await gen.generate_script(
                "Ancient Egypt", sleep_channel
            )

        assert result.title == "Journey Through Ancient Egypt"
        assert result.description == "A calming exploration of the Nile"
        assert "egypt" in result.tags
        assert result.thumbnail_concept == "Pyramids under moonlight"

    @pytest.mark.asyncio
    async def test_long_script_populates_chapters_with_act_titles(
        self, base_config, sleep_channel
    ):
        """The generator should attach a ChapterSpec per act + a Closing chapter."""
        # Fixture acts are a few words long; keep length top-ups out of this test.
        base_config.narration_wpm = 0  # no word target
        gen = ScriptGenerator(base_config)

        outline_dict = {
            "title": "The Fall of Rome",
            "description": "A sleep story about ancient Rome",
            "tags": ["sleep", "history", "rome"],
            "thumbnail_concept": "Ancient Roman ruins at sunset",
            "thumbnail_text": "ROME",
            "acts": [
                {"act_number": 1, "title": "The Forum at Dusk", "summary": "x", "target_minutes": 50},
                {"act_number": 2, "title": "The Senate Falls", "summary": "y", "target_minutes": 50},
                {"act_number": 3, "title": "Embers of Empire", "summary": "z", "target_minutes": 50},
            ],
        }
        act_dict = {
            "segments": [
                {
                    "segment_index": 0,
                    "segment_type": "content",
                    "narration_text": "Once, in the marble city...",
                    "visual_description": "Roman forum at sunset",
                    "duration_estimate_seconds": 300.0,
                },
                {
                    "segment_index": 1,
                    "segment_type": "content",
                    "narration_text": "The columns reached high...",
                    "visual_description": "Marble columns",
                    "duration_estimate_seconds": 300.0,
                },
            ],
        }

        import copy

        async def mock_tool(prompt, tool_name, schema, tool_description=""):
            return (
                copy.deepcopy(outline_dict)
                if tool_name == "submit_story_outline"
                else copy.deepcopy(act_dict)
            )

        with patch.object(gen, "_call_anthropic_with_tool", side_effect=mock_tool):
            result = await gen.generate_script("The Fall of Rome", sleep_channel)

        assert result.chapters is not None
        # 3 acts + 1 closing
        assert len(result.chapters) == 4
        titles = [c.title for c in result.chapters]
        assert titles[0] == "The Forum at Dusk"
        assert titles[1] == "The Senate Falls"
        assert titles[2] == "Embers of Empire"
        assert titles[3] == "Closing"
        # Acts spanning 2 segments each: starts 0, 2, 4; closing at 6 (CTA index)
        starts = [c.start_segment_index for c in result.chapters]
        assert starts == [0, 2, 4, 6]
