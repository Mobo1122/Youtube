"""Sonnet 5.5 replies can start with a thinking block; callers must read text blocks."""
from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from src.config import ChannelConfig
from src.llm_text import response_text
from src.models import ScriptSegment, VideoScript


def _reply(text: str):
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        stop_reason="end_turn",
        usage=SimpleNamespace(input_tokens=10, output_tokens=10),
    )


class FakeClient:
    def __init__(self, text):
        self.text, self.calls = text, []
        self.messages = self

    async def create(self, **kw):
        self.calls.append(kw)
        return _reply(self.text)


def test_response_text_skips_thinking_blocks():
    assert response_text(_reply("hello")) == "hello"


async def test_quality_review_reads_text_and_sizes_length_at_narration_pace(base_config):
    from src.studio import quality_agent

    base_config.narration_wpm = 165
    script = VideoScript(
        title="t", description="d", tags=[], thumbnail_concept="c",
        estimated_total_duration=9000.0,
        script_segments=[ScriptSegment(
            segment_index=0, narration_text=" ".join(["calm"] * 24750),
            visual_description="v", duration_estimate_seconds=600.0,
        )],
    )
    channel = ChannelConfig(name="history_sleep", video_length_minutes=150, tone="calm")
    fake = FakeClient('{"length": 9, "tone": 8, "topic": 8, "quality": 8, "feedback": "ok"}')

    with patch.object(quality_agent, "AsyncAnthropic", return_value=fake):
        score, _ = await quality_agent.review_script(base_config, script, channel, "t")

    assert score > 0.8
    assert fake.calls[0]["thinking"] == {"type": "between_tools"}
    assert "Estimated duration: 150 minutes" in fake.calls[0]["messages"][0]["content"]


async def test_topic_consolidation_uses_a_tool_call(base_config):
    """Prose before the JSON ("Cross-channel overlaps I avoided: ...") made the
    old free-text parse fall back to raw candidates, losing de-duplication."""
    from src.studio import topic_agent

    slot = datetime(2026, 12, 14, 20, 0)
    calls = []

    async def tool(self, prompt, tool_name, schema, tool_description=""):
        calls.append(tool_name)
        return {"selections": [
            {"channel": "history_sleep", "topics": ["Rome at dusk"]},
            {"channel": "not_a_channel", "topics": ["x"]},
        ]}

    with patch("src.script_generator.ScriptGenerator._call_anthropic_with_tool", tool):
        out = await topic_agent._consolidate_topics(
            base_config, {"history_sleep": ["Ur", "Rome at dusk"]},
            {"history_sleep": [slot]}, {},
        )

    assert calls == ["submit_topic_selection"]
    assert out == {"history_sleep": [("Rome at dusk", slot)]}


async def test_script_generator_plain_call_reads_text(base_config):
    from src.script_generator import ScriptGenerator

    gen = ScriptGenerator(base_config)
    fake = FakeClient('{"a": 1}')
    gen.client = fake

    text = await gen._call_anthropic("prompt")

    assert '"a": 1' in text
    assert fake.calls[0]["thinking"] == {"type": "between_tools"}


async def test_topics_come_back_through_a_tool_call(base_config, sample_channel):
    """Free-text JSON broke on hooks quoting philosophers ("..." inside a string)."""
    from src.script_generator import ScriptGenerator

    gen = ScriptGenerator(base_config)
    calls = []

    async def tool(prompt, tool_name, schema, tool_description=""):
        calls.append((tool_name, schema))
        return {"topics": [{
            "rank": 1, "topic": "Time at Night",
            "hook": 'Augustine asked "What then is time?"',
            "estimated_views_potential": "high",
        }]}

    with patch.object(gen, "_call_anthropic_with_tool", side_effect=tool):
        ideas = await gen.generate_topics(sample_channel, count=1)

    assert calls[0][0] == "submit_topics"
    assert ideas[0].hook == 'Augustine asked "What then is time?"'
