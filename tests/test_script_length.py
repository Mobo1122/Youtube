"""Long-form scripts must actually fill the target runtime at the real TTS pace."""
from __future__ import annotations

import pytest

from src.config import ChannelConfig
from src.script_generator import ScriptGenerator

OUTLINE = {"acts": [{"act_number": 1, "title": "Harbour", "summary": "Arrive by boat."}]}
ACT = OUTLINE["acts"][0]


def _seg(words: int) -> dict:
    return {
        "narration_text": " ".join(["calm"] * words),
        "visual_description": "starfield",
        "duration_estimate_seconds": 300.0,
    }


@pytest.fixture
def channel():
    return ChannelConfig(name="history_sleep", video_length_minutes=150, tone="calm")


@pytest.fixture
def gen(base_config):
    base_config.narration_wpm = 160
    return ScriptGenerator(base_config)


class FakeTool:
    """Returns queued segment batches and records the prompts it was sent."""

    def __init__(self, batches):
        self.batches = list(batches)
        self.prompts = []

    async def __call__(self, prompt, tool_name, schema, tool_description=""):
        self.prompts.append(prompt)
        return {"segments": self.batches.pop(0)}


async def test_prompt_asks_for_words_at_configured_pace(gen, channel, monkeypatch):
    # 30-minute act, 5 segments of 360s; at 160 wpm that's 960 words each.
    fake = FakeTool([[_seg(960)] * 5])
    monkeypatch.setattr(gen, "_call_anthropic_with_tool", fake)

    await gen._generate_act_segments("t", channel, OUTLINE, ACT, "", 30.0)

    assert "~960 words" in fake.prompts[0]


async def test_short_act_is_topped_up_until_close_to_target(gen, channel, monkeypatch):
    # Target 30 min x 160 wpm = 4800 words. First pass gives 3000 (62%).
    fake = FakeTool([[_seg(600)] * 5, [_seg(900)] * 2])
    monkeypatch.setattr(gen, "_call_anthropic_with_tool", fake)

    segs = await gen._generate_act_segments("t", channel, OUTLINE, ACT, "", 30.0)

    assert len(fake.prompts) == 2
    assert "1800" in fake.prompts[1]  # tells the model how many words are missing
    assert sum(len(s["narration_text"].split()) for s in segs) == 4800
    assert len(segs) == 7


async def test_full_length_act_is_not_topped_up(gen, channel, monkeypatch):
    fake = FakeTool([[_seg(900)] * 5])  # 4500 words = 94% of 4800
    monkeypatch.setattr(gen, "_call_anthropic_with_tool", fake)

    await gen._generate_act_segments("t", channel, OUTLINE, ACT, "", 30.0)

    assert len(fake.prompts) == 1


async def test_top_ups_are_capped_at_two(gen, channel, monkeypatch):
    fake = FakeTool([[_seg(100)]] * 3)
    monkeypatch.setattr(gen, "_call_anthropic_with_tool", fake)

    segs = await gen._generate_act_segments("t", channel, OUTLINE, ACT, "", 30.0)

    assert len(fake.prompts) == 3  # first pass + 2 top-ups
    assert len(segs) == 3


async def test_top_up_segments_missing_fields_are_repaired(gen, channel, monkeypatch):
    # The model sometimes drops required fields from top-up segments; one bad
    # segment used to fail the whole 150-minute script.
    bare = {"narration_text": " ".join(["calm"] * 800)}
    no_visual = {"narration_text": " ".join(["calm"] * 800), "duration_estimate_seconds": 300.0}
    fake = FakeTool([[_seg(600)] * 5, [bare, no_visual]])
    monkeypatch.setattr(gen, "_call_anthropic_with_tool", fake)

    segs = await gen._generate_act_segments("t", channel, OUTLINE, ACT, "", 30.0)

    for seg in segs:
        assert seg["visual_description"]
        assert 3.0 <= seg["duration_estimate_seconds"] <= 600.0
    # 800 words at 160 wpm = 300 s, estimated from the text.
    assert segs[5]["duration_estimate_seconds"] == pytest.approx(300.0)
    # A missing visual reuses the previous segment's scene.
    assert segs[5]["visual_description"] == "starfield"


async def test_segments_without_narration_are_dropped(gen, channel, monkeypatch):
    fake = FakeTool([[_seg(960)] * 5 + [{"visual_description": "x"}]])
    monkeypatch.setattr(gen, "_call_anthropic_with_tool", fake)

    segs = await gen._generate_act_segments("t", channel, OUTLINE, ACT, "", 30.0)

    assert len(segs) == 5
