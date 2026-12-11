"""Quality gating agent for the Production Studio.

Scores generated scripts and thumbnails, with retry logic to ensure
minimum quality thresholds before proceeding.
"""

from __future__ import annotations

import json
import logging
import re
from typing import List, Tuple

from anthropic import AsyncAnthropic
from src.llm_text import THINKING_OFF, response_text

from src.config import ChannelConfig, PipelineConfig
from src.models import ThumbnailVariant, VideoScript
from src.script_generator import ScriptGenerator

logger = logging.getLogger(__name__)

# Default thresholds (can be overridden via StudioConfig)
DEFAULT_MIN_SCORE = 0.7
DEFAULT_MAX_ATTEMPTS = 3


async def review_script(
    config: PipelineConfig,
    script: VideoScript,
    channel: ChannelConfig,
    topic: str,
) -> Tuple[float, str]:
    """Score a generated script using Claude.

    Rates on four dimensions (0-10 each):
    - Length: approximate match to channel.video_length_minutes
    - Tone: match to channel.tone
    - Topic: coverage of the assigned topic
    - Quality: engagement, coherence, no repetition

    Returns (normalized_score_0_to_1, feedback_string).
    """
    total_words = sum(len(s.narration_text.split()) for s in script.script_segments)
    # Same pace the script generator sizes scripts by (real TTS speed).
    estimated_minutes = total_words / config.narration_wpm
    segment_count = len(script.script_segments)

    prompt = f"""You are a YouTube content quality reviewer. Rate this video script.

Channel niche: {channel.niche}
Target audience: {channel.target_audience}
Expected tone: {channel.tone}
Target length: {channel.video_length_minutes} minutes
Assigned topic: {topic}

Script title: {script.title}
Segment count: {segment_count}
Estimated word count: {total_words}
Estimated duration: {estimated_minutes:.0f} minutes

First 3 segments (sample):
{_format_segments_sample(script)}

Rate on these dimensions (0-10 each):

1. length: Is the estimated duration close to {channel.video_length_minutes} minutes? (±20% is fine)
2. tone: Does the narration match the expected tone?
3. topic: Does the content cover the assigned topic thoroughly?
4. quality: Is the narration engaging, coherent, and free of excessive repetition?

Respond with ONLY valid JSON (no markdown fences):
{{
  "length": 8,
  "tone": 7,
  "topic": 9,
  "quality": 8,
  "feedback": "Brief explanation of any issues"
}}"""

    client = AsyncAnthropic(api_key=config.anthropic.api_key)
    message = await client.messages.create(
        model=config.anthropic.model,
        max_tokens=512,
        thinking=THINKING_OFF,
        messages=[{"role": "user", "content": prompt}],
    )
    text = response_text(message).strip()
    text = re.sub(r"^```(?:json)?\s*\n?", "", text)
    text = re.sub(r"\n?```\s*$", "", text.strip())

    try:
        data = json.loads(text)
        scores = [data.get("length", 5), data.get("tone", 5),
                  data.get("topic", 5), data.get("quality", 5)]
        avg = sum(scores) / len(scores)
        normalized = avg / 10.0
        feedback = data.get("feedback", "")
    except (json.JSONDecodeError, TypeError):
        logger.warning("Failed to parse quality review response, defaulting to 0.5")
        normalized = 0.5
        feedback = "Could not parse review response"

    logger.info(
        "Script review for '%s': score=%.2f feedback=%s",
        topic, normalized, feedback,
    )
    return normalized, feedback


def review_thumbnails(thumbnails: List[ThumbnailVariant]) -> Tuple[float, str]:
    """Score generated thumbnails with deterministic file checks.

    Checks: file exists, file size > 50KB, valid JPEG dimensions 1280x720.
    No Claude call needed — this is a basic sanity check.

    Returns (score_0_to_1, feedback_string).
    """
    if not thumbnails:
        return 0.0, "No thumbnails generated"

    issues = []
    passed = 0

    for tv in thumbnails:
        path = tv.path
        if not path.exists():
            issues.append(f"Variant {tv.variant_index}: file missing")
            continue

        size = path.stat().st_size
        if size < 50 * 1024:
            issues.append(f"Variant {tv.variant_index}: too small ({size} bytes)")
            continue

        # Check dimensions with Pillow
        try:
            from PIL import Image
            with Image.open(path) as img:
                w, h = img.size
                if w < 1200 or h < 600:
                    issues.append(f"Variant {tv.variant_index}: bad dimensions ({w}x{h})")
                    continue
        except Exception as e:
            issues.append(f"Variant {tv.variant_index}: can't open ({e})")
            continue

        passed += 1

    score = passed / len(thumbnails) if thumbnails else 0.0
    feedback = "; ".join(issues) if issues else "All thumbnails OK"
    logger.info("Thumbnail review: score=%.2f (%d/%d passed)", score, passed, len(thumbnails))
    return score, feedback


async def generate_script_with_quality_gate(
    config: PipelineConfig,
    channel: ChannelConfig,
    topic: str,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    min_score: float = DEFAULT_MIN_SCORE,
) -> Tuple[VideoScript, float, str]:
    """Generate a script with quality gating and retry.

    Generates up to max_attempts scripts, scoring each one.
    Returns the best script even if all attempts fall below min_score.

    Returns (best_script, best_score, feedback).
    """
    script_gen = ScriptGenerator(config)
    best_script = None
    best_score = 0.0
    best_feedback = ""

    for attempt in range(1, max_attempts + 1):
        logger.info("Script generation attempt %d/%d for '%s'", attempt, max_attempts, topic)

        script = await script_gen.generate_script(topic, channel)
        score, feedback = await review_script(config, script, channel, topic)

        if best_script is None or score > best_score:
            best_script, best_score, best_feedback = script, score, feedback

        if score >= min_score:
            logger.info("Script passed quality gate on attempt %d (score=%.2f)", attempt, score)
            break

        if attempt < max_attempts:
            logger.info(
                "Script attempt %d scored %.2f (below %.2f): %s — retrying",
                attempt, score, min_score, feedback,
            )

    if best_score < min_score:
        logger.warning(
            "All %d script attempts for '%s' scored below %.2f (best=%.2f). "
            "Proceeding with best available.",
            max_attempts, topic, min_score, best_score,
        )

    return best_script, best_score, best_feedback


def _format_segments_sample(script: VideoScript) -> str:
    """Format the first 3 segments for the review prompt."""
    lines = []
    for seg in script.script_segments[:3]:
        text_preview = seg.narration_text[:300]
        if len(seg.narration_text) > 300:
            text_preview += "..."
        lines.append(
            f"[Segment {seg.segment_index}, {seg.segment_type}] "
            f"({seg.duration_estimate_seconds:.0f}s)\n{text_preview}\n"
        )
    return "\n".join(lines)
