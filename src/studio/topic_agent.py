"""Topic planning agent for the Production Studio.

Plans topics for unfilled calendar slots across all channels.
Uses the existing ScriptGenerator.generate_topics() for Claude-based channels,
and a theme rotation for the Reddit-sourced channel.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Dict, List, Tuple


from src.config import ChannelConfig, PipelineConfig
from src.script_generator import ScriptGenerator
from src.studio.calendar import (
    CalendarEntry,
    ContentCalendar,
    QualityScores,
    make_entry_id,
)

logger = logging.getLogger(__name__)

# Reddit theme rotation — these become the `topic` for reddit_sleep,
# which the RedditSourcer maps to subreddits at production time.
REDDIT_THEMES = [
    "AITA stories",
    "revenge stories",
    "entitled parents stories",
    "TIFU stories",
    "relationship drama",
    "malicious compliance stories",
    "choosing beggars stories",
    "creepy encounter stories",
    "best of Reddit updates",
    "wholesome stories from Reddit",
]


async def plan_topics(
    config: PipelineConfig,
    calendar: ContentCalendar,
    channels: List[ChannelConfig],
) -> List[CalendarEntry]:
    """Plan topics for all channels with unfilled publish slots.

    1. Find unfilled slots per channel (next 10 days).
    2. Generate topic candidates per channel.
    3. One Claude consolidation call to deduplicate across channels.
    4. Return new CalendarEntry objects (not yet added to calendar).
    """
    # Collect slots and candidates per channel
    slots_by_channel: Dict[str, List[datetime]] = {}
    candidates_by_channel: Dict[str, List[str]] = {}
    past_topics_by_channel: Dict[str, List[str]] = {}

    for channel in channels:
        slots = calendar.get_unfilled_slots(channel, days_ahead=10)
        if not slots:
            continue
        slots_by_channel[channel.name] = slots
        past_topics_by_channel[channel.name] = calendar.get_past_topics(channel.name)

    if not slots_by_channel:
        logger.info("No unfilled slots found across any channel")
        return []

    # Generate candidates for each channel
    script_gen = ScriptGenerator(config)
    for channel in channels:
        if channel.name not in slots_by_channel:
            continue

        needed = len(slots_by_channel[channel.name])

        if channel.reddit_sourcing:
            # Reddit channel: rotate through themes
            candidates = _get_reddit_themes(
                needed, past_topics_by_channel.get(channel.name, [])
            )
        else:
            # Claude-generated topics — request 3x for selection buffer
            try:
                ideas = await script_gen.generate_topics(channel, count=needed * 3)
                candidates = [idea.topic for idea in ideas]
            except Exception as e:
                logger.error("Failed to generate topics for %s: %s", channel.name, e)
                candidates = []

        if candidates:
            candidates_by_channel[channel.name] = candidates

    if not candidates_by_channel:
        logger.warning("No topic candidates generated for any channel")
        return []

    # Consolidation: pick the best non-overlapping set across channels
    selected = await _consolidate_topics(
        config, candidates_by_channel, slots_by_channel, past_topics_by_channel
    )

    # Build calendar entries
    now = datetime.now(timezone.utc).isoformat()
    entries: List[CalendarEntry] = []

    for channel_name, topic_date_pairs in selected.items():
        for seq, (topic, pub_date) in enumerate(topic_date_pairs, start=1):
            entry = CalendarEntry(
                entry_id=make_entry_id(channel_name, pub_date, seq),
                channel=channel_name,
                topic=topic,
                status="planned",
                scheduled_publish_date=pub_date.isoformat(),
                quality_scores=QualityScores(),
                created_at=now,
            )
            entries.append(entry)

    logger.info("Planned %d new videos across %d channels", len(entries), len(selected))
    return entries


def _get_reddit_themes(count: int, past_topics: List[str]) -> List[str]:
    """Pick Reddit themes, avoiding recently used ones."""
    # Filter out themes used recently
    available = [t for t in REDDIT_THEMES if t not in past_topics]
    if not available:
        available = list(REDDIT_THEMES)  # Reset if all used

    # Cycle through available themes
    result = []
    idx = 0
    while len(result) < count:
        result.append(available[idx % len(available)])
        idx += 1
    return result


_SELECTION_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "selections": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "channel": {"type": "string"},
                    "topics": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["channel", "topics"],
            },
        },
    },
    "required": ["selections"],
}


async def _consolidate_topics(
    config: PipelineConfig,
    candidates: Dict[str, List[str]],
    slots: Dict[str, List[datetime]],
    past_topics: Dict[str, List[str]],
) -> Dict[str, List[Tuple[str, datetime]]]:
    """Use Claude to pick the best non-overlapping topic set across channels.

    Returns a mapping of channel_name -> [(topic, publish_date), ...].
    """
    # Build the prompt
    channel_sections = []
    for ch_name, topics in candidates.items():
        slot_dates = [dt.strftime("%A %Y-%m-%d %H:%M") for dt in slots[ch_name]]
        past = past_topics.get(ch_name, [])[:20]  # Last 20 for context

        channel_sections.append(
            f"Channel: {ch_name}\n"
            f"  Slots to fill: {slot_dates}\n"
            f"  Candidates: {topics}\n"
            f"  Recent past topics (avoid repeats): {past}"
        )

    prompt = f"""You are a YouTube content strategist managing multiple channels in the "Midnight Universe" network.

Your job: assign one topic to each publish slot across all channels. Ensure:
1. No duplicate or similar topics anywhere in this plan, across all channels
   (e.g. not "Ancient Rome" on two channels, even in different weeks); the
   channels share an audience, so overlapping subjects compete with each other
2. Avoid topics too similar to recent past topics listed for each channel
3. Pick the most engaging, high-potential topics from the candidates
4. For reddit-themed channels, keep the exact theme string as-is

{chr(10).join(channel_sections)}

Submit one selection per channel. Each channel's topic list must have exactly
as many topics as it has slots, in chronological order."""

    # Structured tool output: free-text JSON broke when the model explained
    # its choices first, silently falling back to un-deduplicated candidates.
    from src.script_generator import ScriptGenerator

    try:
        result = await ScriptGenerator(config)._call_anthropic_with_tool(
            prompt, "submit_topic_selection", _SELECTION_SCHEMA,
            tool_description="Submit the chosen topics for every channel's slots.",
        )
        data = {
            sel["channel"]: list(sel.get("topics", []))
            for sel in result.get("selections", [])
            if isinstance(sel, dict) and "channel" in sel
        }
        if not data:
            raise ValueError("empty selection")
    except Exception:
        logger.exception("Topic consolidation failed; using top candidates")
        # Fallback: just use the first N candidates per channel
        data = {
            ch: cands[: len(slots[ch])]
            for ch, cands in candidates.items()
        }

    # Pair topics with their slot dates
    result: Dict[str, List[Tuple[str, datetime]]] = {}
    for ch_name, topics in data.items():
        if ch_name not in slots:
            continue
        ch_slots = slots[ch_name]
        paired = list(zip(topics, ch_slots))
        result[ch_name] = paired

    return result
