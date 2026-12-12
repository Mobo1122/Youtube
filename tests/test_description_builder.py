from __future__ import annotations

from src.config import ChannelConfig
from src.description_builder import (
    build_description,
    _build_chapter_timestamps,
    _format_timestamp,
    _segment_label,
)
from src.models import ChapterSpec, ScriptSegment, VideoScript


def _make_script(num_segments: int = 5, chapters=None) -> VideoScript:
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
        chapters=chapters,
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

    def test_timestamps_are_cumulative_per_segment(self):
        script = _make_script(num_segments=4)
        result = _build_chapter_timestamps(script.script_segments)
        lines = result.strip().split("\n")
        # Line 0 is header, line 1 starts at 0:00, line 2 at 10:00, etc.
        assert lines[1].startswith("0:00")
        assert lines[2].startswith("10:00")
        assert lines[3].startswith("20:00")

    def test_per_segment_hook_label(self):
        script = _make_script(num_segments=5)
        result = _build_chapter_timestamps(script.script_segments)
        assert "Introduction" in result

    def test_per_segment_cta_label(self):
        script = _make_script(num_segments=5)
        result = _build_chapter_timestamps(script.script_segments)
        assert "Goodnight" in result


class TestActLevelChapters:
    def test_act_chapters_use_titles_not_segment_labels(self):
        # 6 segments, 3 acts: each act spans 2 segments.
        chapters = [
            ChapterSpec(title="Act 1: The Garden of Epicurus", start_segment_index=0),
            ChapterSpec(title="Act 2: On Friendship", start_segment_index=2),
            ChapterSpec(title="Act 3: Quiet Pleasures", start_segment_index=4),
        ]
        script = _make_script(num_segments=6, chapters=chapters)
        result = _build_chapter_timestamps(
            script.script_segments, chapters=script.chapters,
        )
        assert "Act 1: The Garden of Epicurus" in result
        assert "Act 2: On Friendship" in result
        assert "Act 3: Quiet Pleasures" in result
        # Should NOT fall back to per-segment labels
        assert "Goodnight" not in result

    def test_act_chapters_compute_cumulative_timestamps(self):
        # Each segment is 600s = 10:00. Acts at indices 0, 2, 4.
        chapters = [
            ChapterSpec(title="Act 1", start_segment_index=0),
            ChapterSpec(title="Act 2", start_segment_index=2),
            ChapterSpec(title="Act 3", start_segment_index=4),
        ]
        script = _make_script(num_segments=6, chapters=chapters)
        result = _build_chapter_timestamps(
            script.script_segments, chapters=script.chapters,
        )
        assert "0:00 Act 1" in result
        assert "20:00 Act 2" in result
        assert "40:00 Act 3" in result

    def test_act_chapters_prepend_intro_when_first_chapter_offset(self):
        # First chapter starts at segment 1, so we should add a 0:00 Introduction.
        chapters = [
            ChapterSpec(title="Act 1", start_segment_index=1),
            ChapterSpec(title="Act 2", start_segment_index=3),
        ]
        script = _make_script(num_segments=5, chapters=chapters)
        result = _build_chapter_timestamps(
            script.script_segments, chapters=script.chapters,
        )
        lines = result.strip().split("\n")
        # Header + Introduction + Act 1 + Act 2
        assert lines[1] == "0:00 Introduction"
        assert "Act 1" in lines[2]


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

    def test_drops_affiliate_block(self):
        """We removed the recommended-products block entirely."""
        script = _make_script()
        channel = _make_channel()
        desc = build_description(script, channel)
        assert "Sleep Products" not in desc
        assert "Recommended" not in desc

    def test_drops_cross_promo_block(self):
        """Channels don't reciprocate, so the universe block is gone."""
        script = _make_script()
        channel = _make_channel("horror_sleep")
        desc = build_description(script, channel)
        assert "Midnight Universe" not in desc
        assert "MidnightPhilosopher" not in desc
        assert "MidnightTrueCrime" not in desc

    def test_includes_hashtags(self):
        script = _make_script()
        channel = _make_channel()
        desc = build_description(script, channel)
        assert "#sleepstory" in desc
        assert "#sleep" in desc

    def test_uses_act_chapters_when_provided(self):
        chapters = [
            ChapterSpec(title="Garden of Epicurus", start_segment_index=0),
            ChapterSpec(title="On Friendship", start_segment_index=2),
            ChapterSpec(title="Closing", start_segment_index=4),
        ]
        script = _make_script(num_segments=5, chapters=chapters)
        channel = _make_channel()
        desc = build_description(script, channel)
        assert "Garden of Epicurus" in desc
        assert "On Friendship" in desc
