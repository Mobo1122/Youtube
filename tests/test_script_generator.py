from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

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
        mock_response = json.dumps(mock_topics)

        with patch.object(
            gen, "_call_anthropic", new_callable=AsyncMock, return_value=mock_response
        ):
            result = await gen.generate_topics(sample_channel, count=2)

        assert isinstance(result, list)
        assert len(result) == 2
        assert all(isinstance(t, TopicIdea) for t in result)
        assert result[0].rank == 1
        assert result[0].topic == "Why SSDs Are Replacing Hard Drives"
        assert result[1].estimated_views_potential == "medium"
