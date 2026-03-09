from __future__ import annotations

import io
import logging
from pathlib import Path
from typing import Dict, List, Optional

import httpx
from PIL import Image

from src.config import ChannelConfig, PipelineConfig
from src.models import ThumbnailVariant, VideoScript

logger = logging.getLogger(__name__)

# Number of thumbnail variants to generate
NUM_VARIANTS = 3

# Cost per Nano Banana Pro image at 1K resolution
COST_PER_IMAGE_USD = 0.080

# Variant angle descriptions to make each thumbnail distinct
_VARIANT_ANGLES = [
    "Use a close-up, dramatic perspective with intense lighting.",
    "Use a wide-angle cinematic composition with vibrant colors.",
    "Use a bold, graphic-design style with abstract shapes and strong contrast.",
]

try:
    import fal_client
except ImportError:
    fal_client = None  # type: ignore[assignment]


class ThumbnailGenerator:
    """Generates YouTube thumbnail variants using Nano Banana (via FAL).

    Each call to generate() produces 2-3 thumbnail variants with:
    - AI-generated images with text baked into the scene
    - Final output as 1280x720 JPEG at quality=95
    """

    def __init__(self, config: PipelineConfig) -> None:
        self.config = config

    async def generate(
        self,
        script: VideoScript,
        dirs: Dict[str, Path],
        channel: ChannelConfig,
    ) -> List[ThumbnailVariant]:
        """Generate 2-3 thumbnail variants for the video."""
        concept = script.thumbnail_concept
        style = channel.thumbnail_style or ""
        thumbnails_dir = dirs["thumbnails"]
        short_title = script.thumbnail_text or self._extract_short_title(script.title)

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
                    concept, style, short_title, i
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

        return variants

    async def _generate_base_image(
        self, concept: str, style: str, title_text: str, variant_index: int
    ) -> bytes:
        """Generate a thumbnail image with text baked in using Nano Banana Pro via FAL."""
        prompt = self._build_thumbnail_prompt(concept, style, title_text, variant_index)

        logger.info(
            "Calling Nano Banana Pro for variant %d (prompt: %.100s...)",
            variant_index,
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
        logger.info(
            "Nano Banana returned URL for variant %d: %s",
            variant_index,
            image_url,
        )

        image_bytes = await self._download_image(image_url)
        return image_bytes

    def _build_thumbnail_prompt(
        self, concept: str, style: str, title_text: str, variant_index: int
    ) -> str:
        """Build the image generation prompt for a thumbnail variant.

        The prompt instructs the AI to render the title text as part of the image
        so it looks naturally integrated rather than overlaid.
        """
        angle = _VARIANT_ANGLES[variant_index % len(_VARIANT_ANGLES)]

        prompt = (
            f"YouTube thumbnail image with bold, stylized text \"{title_text.upper()}\" "
            f"rendered as part of the design — the text should look integrated into "
            f"the scene, not pasted on. "
            f"Concept: {concept}. "
            f"Style: {style}. "
            f"{angle} "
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
        """Extract 2-5 compelling words from a video title.

        Used as fallback when thumbnail_text is not set on the script.
        """
        # Remove common suffixes like "| 150 Min Sleep Story..."
        core = title.split("|")[0].split("—")[0].strip()
        # Remove filler words and keep impactful ones
        filler = {
            "the", "a", "an", "of", "for", "and", "in", "to", "is",
            "how", "why", "what", "with", "your", "that", "this",
        }
        words = [w for w in core.split() if w.lower() not in filler]
        # Take up to 4 words
        return " ".join(words[:4]) if words else core

    async def _download_image(self, url: str) -> bytes:
        """Download image bytes from a URL."""
        logger.info("Downloading thumbnail image from %s", url)

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.get(url)
            response.raise_for_status()

        logger.info("Downloaded %d bytes", len(response.content))
        return response.content
