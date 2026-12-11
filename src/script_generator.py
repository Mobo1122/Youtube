from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import List

from anthropic import AsyncAnthropic
from src.llm_text import THINKING_OFF, response_text

from src.config import ChannelConfig, PipelineConfig
from src.models import ChapterSpec, ScriptSegment, TopicIdea, VideoScript
from src.studio.cost_sink import record_cost

logger = logging.getLogger(__name__)

# Claude Sonnet 4.5 rates: $3/M input tokens, $15/M output tokens
_ANTHROPIC_INPUT_USD_PER_TOKEN = 2.0 / 1_000_000  # claude-sonnet-5-5
_ANTHROPIC_OUTPUT_USD_PER_TOKEN = 10.0 / 1_000_000


# ---------------------------------------------------------------------------
# Tool-use JSON schemas — Anthropic guarantees output matches these.
# ---------------------------------------------------------------------------

_OUTLINE_SCHEMA: dict = {
    "type": "object",
    "required": ["title", "description", "tags", "thumbnail_concept", "thumbnail_text", "acts"],
    "properties": {
        "title": {"type": "string", "description": "YouTube title in sleep-channel engagement style. STRONGLY prefer leading with 'Fall Asleep to...' (or 'Fall Asleep Fast to...', 'Drift Off to...', 'Sleep Tonight to...'). Keep under ~85 chars. Do NOT include a specific duration or runtime."},
        "description": {"type": "string", "description": "YouTube description with sleep/relaxation keywords. Do NOT mention a specific duration or runtime."},
        "tags": {"type": "array", "items": {"type": "string"}},
        "thumbnail_concept": {"type": "string"},
        "thumbnail_text": {"type": "string", "description": "2-5 bold words for the thumbnail overlay."},
        "acts": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["act_number", "title", "summary", "target_minutes"],
                "properties": {
                    "act_number": {"type": "integer"},
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "target_minutes": {"type": "number"},
                },
            },
        },
    },
}

_REDDIT_OUTLINE_SCHEMA: dict = {
    "type": "object",
    "required": ["title", "description", "tags", "thumbnail_concept", "thumbnail_text", "acts"],
    "properties": {
        "title": {"type": "string"},
        "description": {"type": "string"},
        "tags": {"type": "array", "items": {"type": "string"}},
        "thumbnail_concept": {"type": "string"},
        "thumbnail_text": {"type": "string"},
        "acts": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["act_number", "title", "summary", "story_indices", "target_minutes"],
                "properties": {
                    "act_number": {"type": "integer"},
                    "title": {"type": "string"},
                    "summary": {"type": "string"},
                    "story_indices": {"type": "array", "items": {"type": "integer"}},
                    "target_minutes": {"type": "number"},
                },
            },
        },
    },
}

_TOPICS_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "rank": {"type": "integer"},
                    "topic": {"type": "string"},
                    "hook": {"type": "string"},
                    "estimated_views_potential": {
                        "type": "string", "enum": ["low", "medium", "high"],
                    },
                },
                "required": ["rank", "topic", "hook", "estimated_views_potential"],
            },
        },
    },
    "required": ["topics"],
}

_ACT_SEGMENTS_SCHEMA: dict = {
    "type": "object",
    "required": ["segments"],
    "properties": {
        "segments": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["segment_index", "narration_text", "visual_description", "duration_estimate_seconds"],
                "properties": {
                    "segment_index": {"type": "integer"},
                    "segment_type": {"type": "string", "enum": ["hook", "content", "cta"]},
                    "narration_text": {"type": "string"},
                    "visual_description": {"type": "string"},
                    "duration_estimate_seconds": {"type": "number"},
                    "sfx_description": {"type": "string"},
                },
            },
        },
    },
}


def _extract_json(raw: str) -> object:
    """Parse JSON from a Claude response, tolerant of common formatting noise.

    Strips markdown code fences (```json ... ```), trims surrounding whitespace
    and prose, and falls back to extracting the largest balanced {...} or [...]
    span if the whole response isn't pure JSON.
    """
    text = raw.strip()
    # Strip ```json or ``` fences.
    if text.startswith("```"):
        # Drop opening fence line.
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1 :]
        # Drop closing fence.
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3].rstrip()

    text = text.strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass

    # Find the largest balanced object or array span.
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        end = text.rfind(closer)
        if start != -1 and end > start:
            try:
                return json.loads(text[start : end + 1])
            except json.JSONDecodeError:
                continue
    # Last-ditch: re-raise the original error to surface what went wrong.
    return json.loads(text)


class ScriptGenerator:
    """Generates video scripts and topic ideas using Claude."""

    def __init__(self, config: PipelineConfig, video_id: str | None = None) -> None:
        self.config = config
        self.client = AsyncAnthropic(api_key=config.anthropic.api_key)
        # video_id is optional so stage-level CLI callers still work
        self.video_id = video_id

    async def generate_script(self, topic: str, channel: ChannelConfig) -> VideoScript:
        """Build a prompt, call Claude, and parse the JSON response into a VideoScript.

        Routes to multi-call generation for long-form content (>30 minutes).
        """
        if channel.video_length_minutes > 30:
            return await self._generate_long_script(topic, channel)

        prompt = self._build_script_prompt(topic, channel)
        raw = await self._call_anthropic(prompt)
        data = _extract_json(raw)
        return VideoScript(**data)

    async def generate_topics(
        self, channel: ChannelConfig, count: int = 20
    ) -> List[TopicIdea]:
        """Generate ranked topic ideas for a channel."""
        prompt = self._build_topics_prompt(channel, count)
        # Tool input is structured, so quotes inside hooks can't break parsing
        # the way free-text JSON did.
        result = await self._call_anthropic_with_tool(
            prompt, "submit_topics", _TOPICS_SCHEMA,
            tool_description="Submit the ranked topic ideas.",
        )
        return [TopicIdea(**item) for item in result.get("topics", [])
                if isinstance(item, dict)]

    async def generate_script_batch(
        self, topics: List[str], channel: ChannelConfig
    ) -> List[VideoScript]:
        """Generate scripts for multiple topics concurrently."""
        tasks = [self.generate_script(topic, channel) for topic in topics]
        return await asyncio.gather(*tasks)

    async def _generate_long_script(
        self, topic: str, channel: ChannelConfig
    ) -> VideoScript:
        """Generate a long-form script (2-3 hours) via multiple API calls.

        Steps:
        1. Generate story outline with act summaries
        2. Generate segments for each act sequentially
        3. Merge all segments and append CTA
        """
        target_minutes = channel.video_length_minutes
        num_acts = max(3, target_minutes // 30)
        minutes_per_act = target_minutes / num_acts

        logger.info(
            "Generating long-form script: %d minutes, %d acts",
            target_minutes,
            num_acts,
        )

        # Step 1: Generate outline
        outline = await self._generate_outline(topic, channel, num_acts)
        logger.info(
            "Outline generated: %s (%d acts)",
            outline["title"],
            len(outline["acts"]),
        )

        # Step 2: Generate segments for each act, recording chapter boundaries
        all_segments: list[dict] = []
        chapters: list[ChapterSpec] = []
        previous_ending = ""

        for act in outline["acts"]:
            act_start_index = len(all_segments)
            act_segments = await self._generate_act_segments(
                topic, channel, outline, act, previous_ending, minutes_per_act
            )
            all_segments.extend(act_segments)

            chapters.append(ChapterSpec(
                title=act.get("title") or f"Act {act.get('act_number', len(chapters) + 1)}",
                start_segment_index=act_start_index,
            ))

            # Keep last paragraph for continuity
            if act_segments:
                previous_ending = act_segments[-1].get("narration_text", "")[-300:]

            logger.info(
                "Act %d complete: %d segments (total so far: %d)",
                act["act_number"],
                len(act_segments),
                len(all_segments),
            )

        # Step 3: Renumber indices and add CTA
        for i, seg in enumerate(all_segments):
            seg["segment_index"] = i

        cta_index = len(all_segments)
        all_segments.append({
            "segment_index": cta_index,
            "segment_type": "cta",
            "narration_text": (
                "Thank you for listening tonight. If this story helped you "
                "drift off, consider leaving a like and subscribing for more "
                "calming stories. Sweet dreams, and I'll see you next time."
            ),
            "visual_description": "Soft fade to dark background with gentle starfield",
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
        self, topic: str, channel: ChannelConfig, num_acts: int
    ) -> dict:
        """Generate story outline with act summaries."""
        prompt = f"""You are a sleep story writer for the "{channel.niche}" niche.

Channel: {channel.name}
Target audience: {channel.target_audience}
Tone: {channel.tone}
Target length: {channel.video_length_minutes} minutes

Create an outline for a calming sleep story about:
"{topic}"

The story should be divided into {num_acts} acts of roughly equal length.
Write in a style that gradually becomes more soothing and repetitive as the story progresses.

Respond with ONLY valid JSON (no markdown fences):
{{
  "title": "YouTube title in sleep-channel engagement style. STRONGLY prefer leading with 'Fall Asleep to...' (or close variants: 'Fall Asleep Fast to...', 'Drift Off to...', 'Sleep Tonight to...'). The story topic follows the lead phrase. Keep under ~85 chars. Do NOT include a specific duration or runtime.",
  "description": "YouTube description with sleep/relaxation keywords — do NOT mention a specific duration or runtime",
  "tags": ["sleep story", "bedtime", "relaxation", ...],
  "thumbnail_concept": "Calming thumbnail description",
  "thumbnail_text": "2-5 bold words for the thumbnail overlay (must form a meaningful phrase)",
  "acts": [
    {{
      "act_number": 1,
      "title": "Act title",
      "summary": "2-3 sentence summary of what happens in this act. Include key scenes, settings, and emotional beats.",
      "target_minutes": 30
    }}
  ]
}}"""

        return await self._call_anthropic_with_tool(
            prompt, "submit_story_outline", _OUTLINE_SCHEMA,
            tool_description="Submit the structured outline of the sleep story.",
        )

    async def _generate_act_segments(
        self,
        topic: str,
        channel: ChannelConfig,
        outline: dict,
        act: dict,
        previous_ending: str,
        minutes_per_act: float,
    ) -> list[dict]:
        """Generate script segments for a single act."""
        num_segments = max(3, int(minutes_per_act // 6))
        seconds_per_segment = (minutes_per_act * 60) / num_segments
        wpm = self.config.narration_wpm
        words_per_segment = int(seconds_per_segment / 60 * wpm)
        target_words = int(minutes_per_act * wpm)

        continuity = ""
        if previous_ending:
            continuity = f"""
CONTINUITY — the previous act ended with:
\"{previous_ending}\"
Continue seamlessly from this point."""

        outline_summary = "\n".join(
            f"  Act {a['act_number']}: {a['summary']}" for a in outline["acts"]
        )

        prompt = f"""You are writing act {act['act_number']} of a sleep story.

STORY: "{topic}"
TONE: {channel.tone}
FULL OUTLINE:
{outline_summary}

THIS ACT: {act['title']}
{act['summary']}
{continuity}

Write {num_segments} script segments for this act. Each segment should be approximately {seconds_per_segment:.0f} seconds of narration (~{words_per_segment} words at slow sleep-story pace). The whole act must total about {target_words} words — length matters, do not summarise or compress.

STYLE GUIDELINES:
- Write in a calm, slow-paced narration style suitable for sleep
- Use gentle, flowing language with longer sentences
- Include vivid but soothing sensory descriptions
- Gradually slow the pace as the act progresses
- Each visual_description should describe a calming scene suitable for a still image with slow Ken Burns animation
- IMPORTANT: Every visual_description must specify a dark navy/midnight blue background with subtle starfield, muted vintage tones (gold, cream, dusty blue, amber), and a calm premium aesthetic — this is the brand style

Submit the result via the submit_act_segments tool. Each segment must include narration_text, visual_description, and duration_estimate_seconds (~{seconds_per_segment:.1f}s)."""

        result = await self._call_anthropic_with_tool(
            prompt, "submit_act_segments", _ACT_SEGMENTS_SCHEMA,
            tool_description="Submit the structured script segments for this act.",
        )
        raw_segments = result.get("segments", [])

        # Defend against the LLM returning a malformed segment (e.g. a bare
        # string instead of an object). Skip non-dict items and log so the
        # batch keeps moving — the run's soft-retry path handles a
        # subsequent low-segment-count failure cleanly. Without this guard,
        # `seg["segment_type"] = "content"` raises TypeError mid-stage and
        # tanks the whole run.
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

        segments = await self._top_up_act(
            segments, act, target_words, words_per_segment, seconds_per_segment,
        )
        segments = self._repair_segments(segments, act)

        # Mark first segment of act 1 as hook
        if act["act_number"] == 1 and segments:
            segments[0]["segment_type"] = "hook"

        return segments

    def _repair_segments(self, segments: list[dict], act: dict) -> list[dict]:
        """Fill fields the model left out instead of failing the whole script.

        The tool schema isn't enforced server-side, so a segment can arrive
        without visual_description or duration_estimate_seconds (seen on
        top-up calls). Duration is derived from the words at the real TTS
        pace; a missing scene reuses the previous one. Segments with no
        narration carry nothing to say and are dropped.
        """
        wpm = self.config.narration_wpm or 150
        repaired: list[dict] = []
        last_visual = f"{act.get('title', 'A quiet night scene')}, dark navy starfield"
        for seg in segments:
            text = str(seg.get("narration_text") or "").strip()
            if not text:
                logger.warning("Act %s: dropping segment with no narration", act.get("act_number"))
                continue
            seg["narration_text"] = text
            visual = str(seg.get("visual_description") or "").strip()
            seg["visual_description"] = visual or last_visual
            last_visual = seg["visual_description"]
            try:
                duration = float(seg.get("duration_estimate_seconds"))
            except (TypeError, ValueError):
                duration = len(text.split()) / wpm * 60
            seg["duration_estimate_seconds"] = min(600.0, max(3.0, duration))
            repaired.append(seg)
        return repaired

    @staticmethod
    def _word_count(segments: list[dict]) -> int:
        return sum(len(str(s.get("narration_text", "")).split()) for s in segments)

    async def _top_up_act(
        self,
        segments: list[dict],
        act: dict,
        target_words: int,
        words_per_segment: int,
        seconds_per_segment: float,
        max_top_ups: int = 2,
    ) -> list[dict]:
        """Ask for more segments while the act is >10% short of its word target.

        Models reliably under-write long narration (~20% short), and runtime is
        what the channel is selling, so the shortfall is filled rather than
        accepted.
        """
        for _ in range(max_top_ups):
            have = self._word_count(segments)
            missing = target_words - have
            if have >= 0.9 * target_words or not segments:
                break
            extra = max(1, round(missing / max(words_per_segment, 1)))
            logger.info(
                "Act %s is %d words short (%d/%d) — requesting %d more segments",
                act.get("act_number"), missing, have, target_words, extra,
            )
            ending = str(segments[-1].get("narration_text", ""))[-400:]
            prompt = f"""You are continuing act {act['act_number']} of a sleep story: {act['title']}.
{act.get('summary', '')}

The act so far ends with:
\"{ending}\"

The act is {missing} words short of its length. Write {extra} more script segments (~{words_per_segment} words each) that continue seamlessly from that ending, stay within this act, and keep the same calm, slow sleep-story style. Do not wrap up the whole story.

Every visual_description must use the brand style: dark navy/midnight blue background with subtle starfield, muted vintage tones (gold, cream, dusty blue, amber).

Submit via the submit_act_segments tool; each segment needs narration_text, visual_description and duration_estimate_seconds (~{seconds_per_segment:.1f}s)."""
            result = await self._call_anthropic_with_tool(
                prompt, "submit_act_segments", _ACT_SEGMENTS_SCHEMA,
                tool_description="Submit additional script segments for this act.",
            )
            added = [
                {**seg, "segment_type": seg.get("segment_type", "content")}
                for seg in result.get("segments", []) if isinstance(seg, dict)
            ]
            if not added:
                break
            segments = segments + added
        return segments

    def _build_script_prompt(self, topic: str, channel: ChannelConfig) -> str:
        """Build the prompt for script generation.

        Enforces: cold open hook, pattern interrupts, CTA,
        target duration, and JSON output format.
        """
        return f"""You are an expert YouTube scriptwriter for the "{channel.niche}" niche.

Channel: {channel.name}
Target audience: {channel.target_audience}
Tone: {channel.tone}
Target video length: {channel.video_length_minutes} minutes

Write a complete YouTube video script for the following topic:
"{topic}"

REQUIREMENTS:
1. Start with a compelling cold open hook (first 5-10 seconds) that grabs attention immediately.
2. Include pattern interrupts every 60-90 seconds to maintain viewer retention.
3. End with a clear call-to-action (like, subscribe, comment) segment with segment_type "cta".
4. Target a total duration of approximately {channel.video_length_minutes} minutes.
5. Each segment should have narration text and a detailed visual description.
6. Include sound effect suggestions where appropriate.
7. Label each segment with segment_type: "hook" for the opening hook, "cta" for the call-to-action ending, "content" for everything else.

Respond with ONLY valid JSON in this exact format (no markdown fences, no extra text):
{{
  "title": "YouTube title in sleep-channel engagement style. STRONGLY prefer leading with 'Fall Asleep to...' (or 'Fall Asleep Fast to...', 'Drift Off to...', 'Sleep Tonight to...'). Topic follows the lead phrase. Keep under ~85 chars.",
  "description": "YouTube video description with keywords",
  "tags": ["tag1", "tag2", "tag3"],
  "script_segments": [
    {{
      "segment_index": 0,
      "segment_type": "hook",
      "narration_text": "The spoken narration for this segment",
      "visual_description": "Detailed description of visuals for this segment",
      "duration_estimate_seconds": 15.0,
      "sfx_description": "Optional sound effect description or null"
    }}
  ],
  "thumbnail_concept": "Description of an eye-catching thumbnail",
  "thumbnail_text": "2-5 bold words for the thumbnail overlay (must form a meaningful phrase)",
  "estimated_total_duration": 480.0
}}"""

    def _build_topics_prompt(self, channel: ChannelConfig, count: int = 20) -> str:
        """Build the prompt for topic idea generation."""
        return f"""You are a YouTube content strategist specializing in the "{channel.niche}" niche.

Channel: {channel.name}
Target audience: {channel.target_audience}
Tone: {channel.tone}

Generate exactly {count} ranked topic ideas for upcoming YouTube videos.
Rank them by estimated viral potential and audience interest.

Respond with ONLY valid JSON as an array (no markdown fences, no extra text):
[
  {{
    "rank": 1,
    "topic": "Topic title",
    "hook": "A compelling one-line hook for the video",
    "estimated_views_potential": "high"
  }}
]

Use "low", "medium", or "high" for estimated_views_potential."""

    async def _call_anthropic_with_tool(
        self, prompt: str, tool_name: str, tool_schema: dict, tool_description: str = "",
    ) -> dict:
        """Send a prompt to Anthropic and force structured JSON output via tool-use.

        Anthropic constructs the tool-call input server-side from the schema, so
        the result is guaranteed to be valid JSON matching the schema (no
        markdown fences, no escaped-quote bugs in narration text).
        """
        logger.info(
            "Calling Anthropic API with tool '%s' (model=%s)",
            tool_name, self.config.anthropic.model,
        )
        # Current models (Sonnet 5.5+) reject forced tool_choice ("tool"/"any"),
        # so the tool is offered with "auto" and the prompt names it. One retry
        # covers the rare reply that answers in prose instead.
        content = (
            f"{prompt}\n\nReturn your answer by calling the `{tool_name}` tool "
            "with the complete result. Do not reply in plain text."
        )
        message = None
        for attempt in (1, 2):
            message = await self.client.messages.create(
                model=self.config.anthropic.model,
                max_tokens=self.config.anthropic.max_tokens,
                # Sonnet 5.5's way to turn thinking off: keeps the full
                # max_tokens budget for the (long) JSON, as on older models.
                thinking={"type": "between_tools"},
                messages=[{"role": "user", "content": content}],
                tools=[{
                    "name": tool_name,
                    "description": tool_description or f"Return structured {tool_name} data.",
                    "input_schema": tool_schema,
                }],
                tool_choice={"type": "auto"},
            )
            if message.stop_reason == "max_tokens":
                logger.warning(
                    "Anthropic response was truncated (hit max_tokens=%d).",
                    self.config.anthropic.max_tokens,
                )

            self._record_cost(message)

            for block in message.content:
                if getattr(block, "type", None) == "tool_use" and block.name == tool_name:
                    return dict(block.input)
            logger.warning(
                "No %s tool call on attempt %d (stop_reason=%s)",
                tool_name, attempt, message.stop_reason,
            )

        raise RuntimeError(
            f"Anthropic tool-use call did not return a tool_use block (stop_reason={message.stop_reason})"
        )

    def _record_cost(self, message) -> None:
        try:
            usage = message.usage
            in_tokens = getattr(usage, "input_tokens", 0) or 0
            out_tokens = getattr(usage, "output_tokens", 0) or 0
            cost = (
                in_tokens * _ANTHROPIC_INPUT_USD_PER_TOKEN
                + out_tokens * _ANTHROPIC_OUTPUT_USD_PER_TOKEN
            )
            record_cost(
                self.video_id,
                stage="script_generation",
                provider="anthropic",
                units=float(in_tokens + out_tokens),
                unit_type="tokens",
                cost_usd=cost,
            )
        except Exception:
            logger.exception("failed to record anthropic cost")

    async def _call_anthropic(self, prompt: str) -> str:
        """Send a prompt to the Anthropic API and return the text response.

        Strips markdown code fences if present in the response.
        """
        logger.info("Calling Anthropic API (model=%s)", self.config.anthropic.model)
        message = await self.client.messages.create(
            model=self.config.anthropic.model,
            max_tokens=self.config.anthropic.max_tokens,
            thinking=THINKING_OFF,
            messages=[{"role": "user", "content": prompt}],
        )
        if message.stop_reason == "max_tokens":
            logger.warning(
                "Anthropic response was truncated (hit max_tokens=%d). "
                "Consider increasing max_tokens in config.",
                self.config.anthropic.max_tokens,
            )

        # Record token cost to the studio ledger (no-op without video_id)
        try:
            usage = message.usage
            in_tokens = getattr(usage, "input_tokens", 0) or 0
            out_tokens = getattr(usage, "output_tokens", 0) or 0
            cost = (
                in_tokens * _ANTHROPIC_INPUT_USD_PER_TOKEN
                + out_tokens * _ANTHROPIC_OUTPUT_USD_PER_TOKEN
            )
            record_cost(
                self.video_id,
                stage="script_generation",
                provider="anthropic",
                units=float(in_tokens + out_tokens),
                unit_type="tokens",
                cost_usd=cost,
            )
        except Exception:
            logger.exception("failed to record anthropic cost")

        text = response_text(message)

        # Strip markdown code fences if the model wraps JSON in them
        text = re.sub(r"^```(?:json)?\s*\n?", "", text.strip())
        text = re.sub(r"\n?```\s*$", "", text.strip())

        return text.strip()

    def save_script(self, script: VideoScript, path: Path) -> None:
        """Write the script to disk as JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(script.model_dump_json(indent=2))
        logger.info("Script saved to %s", path)
