from __future__ import annotations

import logging
from typing import List, Optional

from src.config import ChannelConfig
from src.models import ScriptSegment, VideoScript

logger = logging.getLogger(__name__)

# Channel display names and taglines for cross-promotion
_CHANNEL_INFO = {
    "reddit_sleep": ("Midnight Redditor", "Reddit stories read for sleep"),
    "philosophy_sleep": ("Midnight Philosopher", "Philosophy & big ideas for bedtime"),
    "horror_sleep": ("Midnight True Crime", "Eerie stories narrated for sleep"),
    "mythology_sleep": ("Midnight Mythologer", "Ancient myths & legends for sleep"),
    "science_sleep": ("Midnight Scientist", "Science & nature to drift off to"),
    "historian_sleep": ("Midnight Historian", "Immersive historical journeys"),
    "history_sleep": ("History Explained", "Civilizations & history for sleep"),
}

# Default affiliate links for sleep products
_AFFILIATE_LINKS = [
    ("Best Sleep Headphones", "https://amzn.to/sleep-headphones"),
    ("Weighted Blanket", "https://amzn.to/weighted-blanket"),
    ("Sleep Mask", "https://amzn.to/sleep-mask"),
    ("White Noise Machine", "https://amzn.to/white-noise"),
]


def build_description(
    script: VideoScript,
    channel: ChannelConfig,
    affiliate_links: Optional[List[tuple]] = None,
    actual_segment_durations: Optional[List[float]] = None,
) -> str:
    """Build a rich YouTube description with chapters, affiliates, and cross-promo.

    Args:
        script: The video script with segments and metadata.
        channel: The channel config for cross-promo context.
        affiliate_links: Optional list of (label, url) tuples. Defaults to sleep product links.

    Returns:
        Formatted description string.
    """
    sections = []

    # 1. Original description from Claude
    sections.append(script.description)

    # 2. Chapter timestamps (mid-roll ad markers)
    chapters = _build_chapter_timestamps(script.script_segments, actual_segment_durations)
    if chapters:
        sections.append(chapters)

    # 3. Affiliate links
    links = affiliate_links if affiliate_links is not None else _AFFILIATE_LINKS
    if links:
        affiliate_section = "🛒 Recommended Sleep Products:"
        for label, url in links:
            affiliate_section += f"\n▸ {label}: {url}"
        sections.append(affiliate_section)

    # 4. Cross-channel promotion
    cross_promo = _build_cross_promo(channel.name)
    if cross_promo:
        sections.append(cross_promo)

    # 5. Hashtags
    sections.append(
        f"#sleepstory #sleep #relaxation #{channel.niche.replace(' ', '').lower()}"
    )

    return "\n\n".join(sections)


def _build_chapter_timestamps(
    segments: List[ScriptSegment],
    actual_segment_durations: Optional[List[float]] = None,
) -> str:
    """Compute chapter timestamps from segment durations.

    Uses actual audio durations when available, falling back to estimates.
    YouTube requires the first timestamp to be 0:00 and at least 3 chapters
    for the chapter feature to activate.

    Returns:
        Formatted chapter string, or empty string if fewer than 3 segments.
    """
    if len(segments) < 3:
        return ""

    use_actual = (
        actual_segment_durations
        and len(actual_segment_durations) == len(segments)
    )

    lines = ["⏱️ Chapters:"]
    cumulative_seconds = 0.0

    for i, seg in enumerate(segments):
        timestamp = _format_timestamp(cumulative_seconds)
        label = _segment_label(seg)
        lines.append(f"{timestamp} {label}")
        if use_actual:
            cumulative_seconds += actual_segment_durations[i]
        else:
            cumulative_seconds += seg.duration_estimate_seconds

    return "\n".join(lines)


def _segment_label(seg: ScriptSegment) -> str:
    """Generate a human-readable label for a segment."""
    if seg.segment_type == "hook":
        return "Introduction"
    elif seg.segment_type == "cta":
        return "Thank You & Goodnight"
    else:
        # Use first few words of narration as chapter title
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


def _build_cross_promo(current_channel: str) -> str:
    """Build Midnight Universe cross-channel promotion section."""
    other_channels = {
        name: info
        for name, info in _CHANNEL_INFO.items()
        if name != current_channel
    }

    if not other_channels:
        return ""

    lines = [
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        "🌙 Part of the Midnight Universe",
        "More calming content from our family of channels:",
    ]
    for name, (display, tagline) in other_channels.items():
        handle = display.replace(" ", "")
        lines.append(f"• @{handle} — {tagline}")
    lines.append("━━━━━━━━━━━━━━━━━━━━━━━━━━━━━")

    return "\n".join(lines)
