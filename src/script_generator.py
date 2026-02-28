from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import List

from anthropic import AsyncAnthropic

from src.config import ChannelConfig, PipelineConfig
from src.models import TopicIdea, VideoScript

logger = logging.getLogger(__name__)


class ScriptGenerator:
    """Generates video scripts and topic ideas using Claude."""

    def __init__(self, config: PipelineConfig) -> None:
        self.config = config
        self.client = AsyncAnthropic(api_key=config.anthropic.api_key)

    async def generate_script(self, topic: str, channel: ChannelConfig) -> VideoScript:
        """Build a prompt, call Claude, and parse the JSON response into a VideoScript."""
        prompt = self._build_script_prompt(topic, channel)
        raw = await self._call_anthropic(prompt)
        data = json.loads(raw)
        return VideoScript(**data)

    async def generate_topics(
        self, channel: ChannelConfig, count: int = 20
    ) -> List[TopicIdea]:
        """Generate ranked topic ideas for a channel."""
        prompt = self._build_topics_prompt(channel, count)
        raw = await self._call_anthropic(prompt)
        data = json.loads(raw)
        return [TopicIdea(**item) for item in data]

    async def generate_script_batch(
        self, topics: List[str], channel: ChannelConfig
    ) -> List[VideoScript]:
        """Generate scripts for multiple topics concurrently."""
        tasks = [self.generate_script(topic, channel) for topic in topics]
        return await asyncio.gather(*tasks)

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
3. End with a clear call-to-action (like, subscribe, comment).
4. Target a total duration of approximately {channel.video_length_minutes} minutes.
5. Each segment should have narration text and a detailed visual description.
6. Include sound effect suggestions where appropriate.

Respond with ONLY valid JSON in this exact format (no markdown fences, no extra text):
{{
  "title": "Compelling YouTube title",
  "description": "YouTube video description with keywords",
  "tags": ["tag1", "tag2", "tag3"],
  "script_segments": [
    {{
      "segment_index": 0,
      "narration_text": "The spoken narration for this segment",
      "visual_description": "Detailed description of visuals for this segment",
      "duration_estimate_seconds": 15.0,
      "sfx_description": "Optional sound effect description or null"
    }}
  ],
  "thumbnail_concept": "Description of an eye-catching thumbnail",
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

    async def _call_anthropic(self, prompt: str) -> str:
        """Send a prompt to the Anthropic API and return the text response.

        Strips markdown code fences if present in the response.
        """
        logger.info("Calling Anthropic API (model=%s)", self.config.anthropic.model)
        message = await self.client.messages.create(
            model=self.config.anthropic.model,
            max_tokens=self.config.anthropic.max_tokens,
            messages=[{"role": "user", "content": prompt}],
        )
        text = message.content[0].text

        # Strip markdown code fences if the model wraps JSON in them
        text = re.sub(r"^```(?:json)?\s*\n?", "", text.strip())
        text = re.sub(r"\n?```\s*$", "", text.strip())

        return text.strip()

    def save_script(self, script: VideoScript, path: Path) -> None:
        """Write the script to disk as JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(script.model_dump_json(indent=2))
        logger.info("Script saved to %s", path)
