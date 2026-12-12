from __future__ import annotations

import logging
from typing import List, Optional

from src.config import ChannelConfig
from src.models import ChapterSpec, ScriptSegment, VideoScript

logger = logging.getLogger(__name__)


def build_description(
    script: VideoScript,
    channel: ChannelConfig,
    actual_segment_durations: Optional[List[float]] = None,
) -> str:
    """Build a YouTube description with chapters and hashtags.

    Args:
        script: The video script with segments and metadata.
        channel: Channel config (used only for hashtag niche tag).
        actual_segment_durations: Optional list of probed audio durations
            (one per segment). Falls back to script duration estimates.

    Returns:
        Formatted description string.
    """
    sections: list[str] = []

    # 1. Original description from Claude
    sections.append(script.description)

    # 2. Chapter timestamps
    chapters = _build_chapter_timestamps(
        script.script_segments,
        chapters=script.chapters,
        actual_segment_durations=actual_segment_durations,
    )
    if chapters:
        sections.append(chapters)

    # 3. Hashtags
    sections.append(
        f"#sleepstory #sleep #relaxation #{channel.niche.replace(' ', '').lower()}"
    )

    return "\n\n".join(sections)


def _build_chapter_timestamps(
    segments: List[ScriptSegment],
    chapters: Optional[List[ChapterSpec]] = None,
    actual_segment_durations: Optional[List[float]] = None,
) -> str:
    """Compute chapter timestamps.

    If `chapters` is provided (long-form scripts), emit one entry per
    ChapterSpec using the act title — much cleaner than per-segment
    chapters with auto-generated labels.

    If not provided, fall back to per-segment chapters using the
    legacy ``_segment_label`` heuristic. YouTube needs the first
    timestamp at 0:00 and at least 3 chapters total for the feature
    to activate.
    """
    if len(segments) < 3:
        return ""

    use_actual = (
        actual_segment_durations
        and len(actual_segment_durations) == len(segments)
    )

    def duration(i: int) -> float:
        if use_actual:
            return actual_segment_durations[i]
        return segments[i].duration_estimate_seconds

    # Cumulative segment start times (so we can look up any chapter's start)
    starts = [0.0]
    for i in range(len(segments) - 1):
        starts.append(starts[-1] + duration(i))

    lines = ["⏱️ Chapters:"]

    if chapters:
        # Act-level chapters with named titles. Always lead with
        # "Introduction" at 0:00 even when the first chapter is later.
        first_chapter = chapters[0]
        if first_chapter.start_segment_index > 0:
            lines.append(f"0:00 Introduction")
        for i, ch in enumerate(chapters):
            idx = max(0, min(ch.start_segment_index, len(segments) - 1))
            timestamp = _format_timestamp(starts[idx])
            # Don't emit a duplicate "Introduction" if the first chapter
            # is also at index 0.
            if i == 0 and idx == 0 and ch.title.lower() != "introduction":
                # Replace the auto-Introduction with the real first chapter.
                lines.append(f"{timestamp} {ch.title}")
            else:
                lines.append(f"{timestamp} {ch.title}")
    else:
        for i, seg in enumerate(segments):
            timestamp = _format_timestamp(starts[i])
            lines.append(f"{timestamp} {_segment_label(seg)}")

    return "\n".join(lines)


def _segment_label(seg: ScriptSegment) -> str:
    """Generate a human-readable label for a segment (legacy fallback)."""
    if seg.segment_type == "hook":
        return "Introduction"
    elif seg.segment_type == "cta":
        return "Thank You & Goodnight"
    else:
        words = seg.narration_text.split()[:8]
        title = " ".join(words)
        if len(seg.narration_text.split()) > 8:
            title += "..."
        return title


def _format_timestamp(seconds: float) -> str:
    """Format seconds into H:MM:SS or M:SS timestamp for YouTube chapters."""
    total = int(seconds)
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60

    if h > 0:
        return f"{h}:{m:02d}:{s:02d}"
    else:
        return f"{m}:{s:02d}"
