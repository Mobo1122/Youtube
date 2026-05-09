from __future__ import annotations

import json
import logging
import re
from typing import List

from src.config import ChannelConfig, PipelineConfig
from src.models import ChapterSpec, RedditStory, ScriptSegment, VideoScript
from src.script_generator import (
    ScriptGenerator,
    _extract_json,
    _ACT_SEGMENTS_SCHEMA,
    _REDDIT_OUTLINE_SCHEMA,
)

logger = logging.getLogger(__name__)


class RedditScriptGenerator:
    """Generates VideoScripts from real Reddit stories.

    Uses Claude to arrange, format, and add transitions to sourced Reddit posts
    while preserving the original story text faithfully.
    """

    def __init__(self, config: PipelineConfig, video_id: str | None = None) -> None:
        self.config = config
        self.video_id = video_id
        # Delegate Claude calls through ScriptGenerator so costs flow to the ledger
        self._script_gen = ScriptGenerator(config, video_id=video_id)

    async def generate_reddit_script(
        self,
        stories: List[RedditStory],
        channel: ChannelConfig,
    ) -> VideoScript:
        """Generate a VideoScript from real Reddit stories.

        Steps:
        1. Send story metadata to Claude for outline (ordering, title, acts)
        2. For each act, send full story text for narration formatting
        3. Assemble into VideoScript

        Args:
            stories: List of sourced RedditStory objects.
            channel: Channel configuration.

        Returns:
            A VideoScript with segments based on real Reddit stories.
        """
        target_minutes = channel.video_length_minutes
        num_acts = max(3, target_minutes // 30)
        minutes_per_act = target_minutes / num_acts

        logger.info(
            "Generating Reddit script from %d stories, %d acts, %d min target",
            len(stories), num_acts, target_minutes,
        )

        # Step 1: Generate outline (ordering + metadata)
        outline = await self._generate_outline(stories, channel, num_acts)
        logger.info("Outline generated: %s", outline["title"])

        # Step 2: Generate segments for each act, recording chapter boundaries
        all_segments: list[dict] = []
        chapters: list[ChapterSpec] = []
        previous_ending = ""

        for act in outline["acts"]:
            # Get the stories assigned to this act
            act_story_indices = act.get("story_indices", [])
            act_stories = [stories[i] for i in act_story_indices if i < len(stories)]

            # Fallback: if no indices, distribute evenly
            if not act_stories:
                act_num = act["act_number"]
                stories_per_act = max(1, len(stories) // num_acts)
                start = (act_num - 1) * stories_per_act
                end = start + stories_per_act if act_num < num_acts else len(stories)
                act_stories = stories[start:end]

            act_start_index = len(all_segments)
            act_segments = await self._generate_act_segments(
                act_stories, channel, outline, act, previous_ending, minutes_per_act,
            )
            all_segments.extend(act_segments)

            chapters.append(ChapterSpec(
                title=act.get("title") or f"Act {act.get('act_number', len(chapters) + 1)}",
                start_segment_index=act_start_index,
            ))

            if act_segments:
                previous_ending = act_segments[-1].get("narration_text", "")[-300:]

            logger.info(
                "Act %d complete: %d segments (%d stories)",
                act["act_number"], len(act_segments), len(act_stories),
            )

        # Step 3: Renumber and add CTA
        for i, seg in enumerate(all_segments):
            seg["segment_index"] = i

        cta_index = len(all_segments)
        all_segments.append({
            "segment_index": cta_index,
            "segment_type": "cta",
            "narration_text": (
                "Thank you for listening tonight. If these stories helped you "
                "drift off, consider leaving a like and subscribing for more "
                "calming Reddit stories. Sweet dreams, and I'll see you next time."
            ),
            "visual_description": "Soft fade to dark cozy room with gentle starfield overlay",
            "duration_estimate_seconds": 15.0,
        })
        chapters.append(ChapterSpec(
            title="Closing",
            start_segment_index=cta_index,
        ))

        total_duration = sum(s["duration_estimate_seconds"] for s in all_segments)

        return VideoScript(
            title=outline["title"],
            description=outline["description"],
            tags=outline["tags"],
            script_segments=[ScriptSegment(**s) for s in all_segments],
            thumbnail_concept=outline["thumbnail_concept"],
            thumbnail_text=outline.get("thumbnail_text", ""),
            estimated_total_duration=total_duration,
            chapters=chapters,
        )

    async def _generate_outline(
        self,
        stories: List[RedditStory],
        channel: ChannelConfig,
        num_acts: int,
    ) -> dict:
        """Generate outline: story ordering, title, description, act groupings."""
        story_summaries = []
        for i, s in enumerate(stories):
            story_summaries.append(
                f"  [{i}] r/{s.subreddit} | \"{s.title}\" | {s.word_count} words | score: {s.score}"
            )
        stories_list = "\n".join(story_summaries)

        prompt = f"""You are producing a Reddit stories compilation video for the "{channel.niche}" niche.

Channel: {channel.name}
Target audience: {channel.target_audience}
Tone: {channel.tone}
Target length: {channel.video_length_minutes} minutes

Here are the real Reddit stories available (by index):
{stories_list}

Your job:
1. Choose the best ordering for emotional variety (mix funny, dramatic, heartwarming, tense)
2. Group them into {num_acts} acts of roughly equal narration time
3. Create a compelling YouTube title and description for this compilation

Respond with ONLY valid JSON (no markdown fences):
{{
  "title": "YouTube title in sleep-channel engagement style. STRONGLY prefer leading with 'Fall Asleep to...' (or 'Fall Asleep Fast to...', 'Drift Off to...', 'Sleep Tonight to...'). Examples: 'Fall Asleep to Hauntingly Calm Reddit Stories', 'Drift Off to Real AITA Tales'. Keep under ~85 chars. Do NOT include a specific duration or runtime.",
  "description": "YouTube description with sleep/relaxation keywords. Mention it contains real Reddit stories. Do NOT mention a specific duration or runtime.",
  "tags": ["reddit stories", "sleep story", "AITA", "relaxation", ...],
  "thumbnail_concept": "Calming thumbnail description with Reddit/story theme",
  "thumbnail_text": "2-5 bold words for thumbnail overlay",
  "acts": [
    {{
      "act_number": 1,
      "title": "Act title reflecting the stories in this group",
      "summary": "Brief description of the emotional arc of this act",
      "story_indices": [0, 2, 5],
      "target_minutes": 30
    }}
  ]
}}

IMPORTANT:
- Every story index must appear in exactly one act
- Order stories within acts for good emotional flow
- The title should feel like a curated compilation, not a random dump"""

        return await self._script_gen._call_anthropic_with_tool(
            prompt, "submit_reddit_outline", _REDDIT_OUTLINE_SCHEMA,
            tool_description="Submit the Reddit-stories compilation outline.",
        )

    async def _generate_act_segments(
        self,
        stories: List[RedditStory],
        channel: ChannelConfig,
        outline: dict,
        act: dict,
        previous_ending: str,
        minutes_per_act: float,
    ) -> list[dict]:
        """Generate narration segments for an act's stories."""
        # Build the stories text block
        stories_text = []
        for i, story in enumerate(stories):
            stories_text.append(
                f"--- STORY {i + 1} ---\n"
                f"Subreddit: r/{story.subreddit}\n"
                f"Title: {story.title}\n"
                f"Author: u/{story.author}\n"
                f"Score: {story.score}\n\n"
                f"{story.selftext}\n"
                f"--- END STORY {i + 1} ---"
            )
        all_stories_text = "\n\n".join(stories_text)

        continuity = ""
        if previous_ending:
            continuity = f"""
CONTINUITY — the previous act ended with:
\"{previous_ending}\"
Transition smoothly from this point."""

        # Calculate segment count: roughly 1 segment per story, plus transitions
        num_segments = max(3, len(stories) * 2)  # story + transition segments
        seconds_per_segment = (minutes_per_act * 60) / num_segments

        prompt = f"""You are narrating act {act['act_number']} of a Reddit stories compilation for sleep.

CHANNEL TONE: {channel.tone}
ACT THEME: {act['title']}
{continuity}

Below are the REAL Reddit stories for this act. You must narrate them FAITHFULLY — this is narration of real posts, not fiction.

{all_stories_text}

NARRATION RULES:
1. READ EACH STORY IN FIRST PERSON as the original poster wrote it. The narrator IS the OP.
2. Before each story, add a brief third-person intro: "This next story comes from r/AmITheAsshole, where a user found themselves in quite the predicament..."
3. Between stories, add a soft transition: "And now, let us move to another story..." or similar
4. PRESERVE the original story faithfully — do not invent details or change the narrative
5. Clean up Reddit formatting: remove "Edit: thanks for the gold", "TLDR", update markers, etc.
6. Fix obvious typos but keep the poster's voice and style
7. Narrate in a calm, soothing pace suitable for sleep
8. Gradually slow the pace as the act progresses
9. IMPORTANT: Every visual_description must specify a dark navy/midnight blue background with subtle starfield, muted vintage tones (gold, cream, dusty blue, amber), and a calm premium aesthetic — this is the brand style

Output {num_segments} segments. Each segment should be ~{seconds_per_segment:.0f} seconds (~{int(seconds_per_segment * 2)} words). Submit via the submit_act_segments tool."""

        result = await self._script_gen._call_anthropic_with_tool(
            prompt, "submit_act_segments", _ACT_SEGMENTS_SCHEMA,
            tool_description="Submit the structured Reddit-narration script segments.",
        )
        raw_segments = result.get("segments", [])

        # Defend against the LLM returning a malformed segment. See the
        # parallel comment in src/script_generator.py — same fix.
        segments = []
        for i, seg in enumerate(raw_segments):
            if not isinstance(seg, dict):
                logger.warning(
                    "Act %s segment %d returned non-dict (%s) — skipping",
                    act.get("act_number"), i, type(seg).__name__,
                )
                continue
            if "segment_type" not in seg:
                seg["segment_type"] = "content"
            segments.append(seg)

        # Mark first segment of act 1 as hook
        if act["act_number"] == 1 and segments:
            segments[0]["segment_type"] = "hook"

        return segments
