from __future__ import annotations

import io
import json
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional

import httpx
from PIL import Image

from src.config import ChannelConfig, PipelineConfig
from src.models import ThumbnailVariant, VideoScript
from src.studio.cost_sink import record_cost

logger = logging.getLogger(__name__)

# Number of thumbnail variants to generate per video
NUM_VARIANTS = 3

# Cost per Nano Banana Pro image at 1K resolution
COST_PER_IMAGE_USD = 0.080

# Fallback composition templates if channel has none configured
_DEFAULT_TEMPLATES = [
    "Centered subject framed by thin circular gold border, dark navy background with scattered stars, text at bottom in cream serif font",
    "Split composition with subject on left, dark starfield right with text, warm amber glow, muted vintage palette",
    "Bird's-eye atmospheric scene, subject small in vast navy landscape, text large and centered, gold accent lighting",
    "Dramatic close-up with subject emerging from shadows, crescent moon above, text overlaid in bold cream, dark navy surround",
]

try:
    import fal_client
except ImportError:
    fal_client = None  # type: ignore[assignment]


class ThumbnailGenerator:
    """Generates YouTube thumbnail variants using Nano Banana (via FAL).

    Each call to generate() produces 2-3 thumbnail variants with:
    - AI-generated images with text baked into the scene
    - Rotating composition templates across videos to avoid thumbnail spam
    - Final output as 1280x720 JPEG at quality=95
    """

    def __init__(self, config: PipelineConfig, video_id: str | None = None) -> None:
        self.config = config
        if config.fal.api_key and not os.environ.get("FAL_KEY"):
            os.environ["FAL_KEY"] = config.fal.api_key
        # video_id is optional so stage-level CLI callers still work
        self.video_id = video_id

    async def generate(
        self,
        script: VideoScript,
        dirs: Dict[str, Path],
        channel: ChannelConfig,
    ) -> List[ThumbnailVariant]:
        """Generate thumbnail variants for the video using rotating templates."""
        concept = script.thumbnail_concept
        style = channel.thumbnail_style or ""
        thumbnails_dir = dirs["thumbnails"]
        short_title = script.thumbnail_text or self._extract_short_title(script.title)

        # Pick the composition template for this video (rotates across videos)
        templates = channel.thumbnail_templates or _DEFAULT_TEMPLATES
        template_idx = _load_template_index(self.config.output_dir, channel.name)
        template = templates[template_idx % len(templates)]

        logger.info(
            "Using thumbnail template %d/%d for '%s'",
            template_idx % len(templates) + 1,
            len(templates),
            channel.name,
        )

        variants: List[ThumbnailVariant] = []

        for i in range(NUM_VARIANTS):
            logger.info(
                "Generating thumbnail variant %d/%d for '%s'",
                i + 1,
                NUM_VARIANTS,
                script.title,
            )

            try:
                base_image_bytes = await self._generate_base_image(
                    concept, style, short_title, template
                )
            except Exception as exc:
                logger.error(
                    "Failed to generate base image for variant %d: %s", i, exc
                )
                raise

            output_path = thumbnails_dir / f"thumbnail_{i:02d}.jpg"
            self._save_thumbnail(base_image_bytes, output_path)

            variant = ThumbnailVariant(variant_index=i, path=output_path)
            variants.append(variant)

            logger.info(
                "Thumbnail variant %d saved to %s", i, output_path
            )

        # Advance the template index for next video
        _save_template_index(self.config.output_dir, channel.name, template_idx + 1)

        return variants

    async def _generate_base_image(
        self, concept: str, style: str, title_text: str, template: str
    ) -> bytes:
        """Generate a thumbnail image with text baked in using Nano Banana Pro via FAL."""
        prompt = self._build_thumbnail_prompt(concept, style, title_text, template)

        logger.info(
            "Calling Nano Banana Pro (prompt: %.100s...)",
            prompt,
        )

        result = await fal_client.run_async(
            "fal-ai/nano-banana-pro",
            arguments={
                "prompt": prompt,
                "num_images": 1,
                "aspect_ratio": "16:9",
                "resolution": "1K",
                "output_format": "jpeg",
            },
        )

        image_url = result["images"][0]["url"]
        logger.info("Nano Banana returned URL: %s", image_url)

        image_bytes = await self._download_image(image_url)

        # Record FAL Nano Banana Pro image cost to the studio ledger
        record_cost(
            self.video_id,
            stage="thumbnail_generation",
            provider="fal",
            units=1.0,
            unit_type="images",
            cost_usd=COST_PER_IMAGE_USD,
        )

        return image_bytes

    def _build_thumbnail_prompt(
        self, concept: str, style: str, title_text: str, template: str
    ) -> str:
        """Build the image generation prompt for a thumbnail.

        Uses the channel's rotating composition template for layout direction
        and the brand style for visual consistency.
        """
        prompt = (
            f"YouTube thumbnail image with bold, stylized text \"{title_text.upper()}\" "
            f"rendered as part of the design — the text should look integrated into "
            f"the scene, not pasted on. "
            f"Concept: {concept}. "
            f"Style: {style}. "
            f"Composition: {template}. "
            f"The image should be eye-catching, high resolution, "
            f"and suitable for a YouTube thumbnail."
        )

        return prompt

    def _save_thumbnail(
        self,
        base_image_bytes: bytes,
        output_path: Path,
    ) -> None:
        """Resize the AI-generated image to 1280x720 and save as JPEG."""
        img = Image.open(io.BytesIO(base_image_bytes))
        img = img.resize((1280, 720), Image.LANCZOS)
        img = img.convert("RGB")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(output_path), "JPEG", quality=95)

        logger.info(
            "Thumbnail saved: %s (%dx%d)",
            output_path,
            img.width,
            img.height,
        )

    @staticmethod
    def _extract_short_title(title: str) -> str:
        """Extract 2-5 compelling words from a video title."""
        core = title.split("|")[0].split("—")[0].strip()
        filler = {
            "the", "a", "an", "of", "for", "and", "in", "to", "is",
            "how", "why", "what", "with", "your", "that", "this",
        }
        words = [w for w in core.split() if w.lower() not in filler]
        return " ".join(words[:4]) if words else core

    async def _download_image(self, url: str) -> bytes:
        """Download image bytes from a URL."""
        logger.info("Downloading thumbnail image from %s", url)

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.get(url)
            response.raise_for_status()

        logger.info("Downloaded %d bytes", len(response.content))
        return response.content


def _load_template_index(output_dir: Path, channel_name: str) -> int:
    """Load the last-used thumbnail template index for rotation."""
    path = output_dir / channel_name / "_last_template_idx.json"
    if path.exists():
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, TypeError):
            return 0
    return 0


def _save_template_index(output_dir: Path, channel_name: str, idx: int) -> None:
    """Save the next thumbnail template index for rotation."""
    path = output_dir / channel_name / "_last_template_idx.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(idx))
