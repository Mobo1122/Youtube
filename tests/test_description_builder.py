from __future__ import annotations

from src.config import ChannelConfig
from src.description_builder import (
    build_description,
    _build_chapter_timestamps,
    _build_cross_promo,
    _format_timestamp,
    _segment_label,
)
from src.models import ScriptSegment, VideoScript


def _make_script(num_segments: int = 5) -> VideoScript:
    """Build a test VideoScript with a given number of segments."""
    segments = []
    for i in range(num_segments):
        seg_type = "hook" if i == 0 else ("cta" if i == num_segments - 1 else "content")
        segments.append(
            ScriptSegment(
                segment_index=i,
                segment_type=seg_type,
                narration_text=f"This is segment number {i} with some narration text here.",
                visual_description="Test visual",
                duration_estimate_seconds=600.0,
            )
        )
    return VideoScript(
        title="The Fall of Ancient Rome",
        description="A calming sleep story about the fall of Rome.",
        tags=["sleep", "history", "rome"],
        script_segments=segments,
        thumbnail_concept="Roman ruins at sunset",
        thumbnail_text="Ancient Rome",
        estimated_total_duration=num_segments * 600.0,
    )


def _make_channel(name: str = "philosophy_sleep") -> ChannelConfig:
    return ChannelConfig(
        name=name,
        niche="philosophy and wisdom",
        target_audience="adults seeking calm",
        tone="calm, storytelling",
    )


class TestFormatTimestamp:
    def test_zero(self):
        assert _format_timestamp(0) == "0:00"

    def test_seconds_only(self):
        assert _format_timestamp(45) == "0:45"

    def test_minutes_and_seconds(self):
        assert _format_timestamp(125) == "2:05"

    def test_hours(self):
        assert _format_timestamp(3661) == "1:01:01"

    def test_large_duration(self):
        assert _format_timestamp(9000) == "2:30:00"


class TestSegmentLabel:
    def test_hook_label(self):
        seg = ScriptSegment(
            segment_index=0, segment_type="hook",
            narration_text="Welcome to the story",
            visual_description="test", duration_estimate_seconds=10.0,
        )
        assert _segment_label(seg) == "Introduction"

    def test_cta_label(self):
        seg = ScriptSegment(
            segment_index=5, segment_type="cta",
            narration_text="Thanks for watching",
            visual_description="test", duration_estimate_seconds=10.0,
        )
        assert _segment_label(seg) == "Thank You & Goodnight"

    def test_content_label_uses_first_words(self):
        seg = ScriptSegment(
            segment_index=1, segment_type="content",
            narration_text="The ancient Romans built magnificent structures across their empire",
            visual_description="test", duration_estimate_seconds=300.0,
        )
        label = _segment_label(seg)
        assert "ancient Romans" in label
        assert label.endswith("...")


class TestBuildChapterTimestamps:
    def test_fewer_than_3_segments_returns_empty(self):
        script = _make_script(num_segments=2)
        result = _build_chapter_timestamps(script.script_segments)
        assert result == ""

    def test_3_segments_returns_chapters(self):
        script = _make_script(num_segments=3)
        result = _build_chapter_timestamps(script.script_segments)
        assert "0:00" in result
        assert "Chapters" in result

    def test_timestamps_are_cumulative(self):
        script = _make_script(num_segments=4)
        result = _build_chapter_timestamps(script.script_segments)
        lines = result.strip().split("\n")
        # Line 0 is header, line 1 starts at 0:00, line 2 at 10:00, etc.
        assert lines[1].startswith("0:00")
        assert lines[2].startswith("10:00")
        assert lines[3].startswith("20:00")

    def test_hook_shows_introduction(self):
        script = _make_script(num_segments=5)
        result = _build_chapter_timestamps(script.script_segments)
        assert "Introduction" in result

    def test_cta_shows_goodnight(self):
        script = _make_script(num_segments=5)
        result = _build_chapter_timestamps(script.script_segments)
        assert "Goodnight" in result


class TestBuildCrossPromo:
    def test_excludes_current_channel(self):
        result = _build_cross_promo("philosophy_sleep")
        assert "MidnightPhilosopher" not in result

    def test_includes_other_channels(self):
        result = _build_cross_promo("philosophy_sleep")
        assert "MidnightRedditor" in result
        assert "MidnightHistorian" in result

    def test_returns_empty_for_unknown_channel(self):
        # Unknown channel means all channels are "other" — still returns promo
        result = _build_cross_promo("unknown_channel")
        assert "MidnightRedditor" in result


class TestBuildDescription:
    def test_includes_original_description(self):
        script = _make_script()
        channel = _make_channel()
        desc = build_description(script, channel)
        assert "calming sleep story about the fall of Rome" in desc

    def test_includes_chapters(self):
        script = _make_script(num_segments=5)
        channel = _make_channel()
        desc = build_description(script, channel)
        assert "0:00" in desc
        assert "Chapters" in desc

    def test_includes_affiliate_links(self):
        script = _make_script()
        channel = _make_channel()
        desc = build_description(script, channel)
        assert "Sleep Products" in desc

    def test_custom_affiliate_links(self):
        script = _make_script()
        channel = _make_channel()
        custom = [("My Product", "https://example.com")]
        desc = build_description(script, channel, affiliate_links=custom)
        assert "My Product" in desc
        assert "https://example.com" in desc

    def test_includes_cross_promo(self):
        script = _make_script()
        channel = _make_channel("horror_sleep")
        desc = build_description(script, channel)
        assert "MidnightPhilosopher" in desc
        assert "MidnightTrueCrime" not in desc  # shouldn't promo self

    def test_includes_hashtags(self):
        script = _make_script()
        channel = _make_channel()
        desc = build_description(script, channel)
        assert "#sleepstory" in desc
        assert "#sleep" in desc
