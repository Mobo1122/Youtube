from __future__ import annotations

import io
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional

import httpx
from PIL import Image, ImageDraw, ImageFont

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

# Common filler / low-impact words to strip from short titles
_FILLER_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been",
    "why", "how", "what", "when", "where", "who", "which",
    "to", "for", "of", "in", "on", "at", "by", "and", "or",
    "but", "not", "with", "from", "its", "it", "this", "that",
    "do", "does", "did", "has", "have", "had", "will", "would",
    "can", "could", "should", "shall", "may", "might", "your",
    "you", "we", "they", "i", "my", "our", "their", "about",
}

try:
    import fal_client
except ImportError:
    fal_client = None  # type: ignore[assignment]


class ThumbnailGenerator:
    """Generates YouTube thumbnail variants using Nano Banana (via FAL) and Pillow compositing.

    Each call to generate() produces 2-3 thumbnail variants with:
    - AI-generated base images matching the video's thumbnail concept
    - Bold title text overlay (2-5 compelling words)
    - High-contrast colors and subtle vignette effect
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
        short_title = self._extract_short_title(script.title)
        concept = script.thumbnail_concept
        style = channel.thumbnail_style or ""
        thumbnails_dir = dirs["thumbnails"]

        variants: List[ThumbnailVariant] = []

        for i in range(NUM_VARIANTS):
            logger.info(
                "Generating thumbnail variant %d/%d for '%s'",
                i + 1,
                NUM_VARIANTS,
                script.title,
            )

            try:
                base_image_bytes = await self._generate_base_image(concept, style, i)
            except Exception as exc:
                logger.error(
                    "Failed to generate base image for variant %d: %s", i, exc
                )
                raise

            output_path = thumbnails_dir / f"thumbnail_{i:02d}.jpg"
            self._composite_thumbnail(base_image_bytes, short_title, output_path)

            variant = ThumbnailVariant(variant_index=i, path=output_path)
            variants.append(variant)

            logger.info(
                "Thumbnail variant %d saved to %s", i, output_path
            )

        return variants

    async def _generate_base_image(
        self, concept: str, style: str, variant_index: int
    ) -> bytes:
        """Generate a base thumbnail image using Nano Banana Pro via FAL."""
        prompt = self._build_thumbnail_prompt(concept, style, variant_index)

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
        self, concept: str, style: str, variant_index: int
    ) -> str:
        """Build the image generation prompt for a thumbnail variant."""
        angle = _VARIANT_ANGLES[variant_index % len(_VARIANT_ANGLES)]

        prompt = (
            f"YouTube thumbnail image, no text or letters in the image. "
            f"Concept: {concept}. "
            f"Style: {style}. "
            f"{angle} "
            f"The image should be eye-catching, high resolution, "
            f"and suitable for a YouTube thumbnail."
        )

        return prompt

    def _composite_thumbnail(
        self,
        base_image_bytes: bytes,
        title: str,
        output_path: Path,
    ) -> None:
        """Composite a thumbnail with text overlay, vignette, and styling."""
        img = Image.open(io.BytesIO(base_image_bytes))
        img = img.resize((1280, 720), Image.LANCZOS)
        img = img.convert("RGB")

        self._apply_vignette(img)

        draw = ImageDraw.Draw(img)
        font = self._load_font(size=72)

        x, y = 640, 580

        outline_offsets = [
            (-3, -3), (-3, 3), (3, -3), (3, 3),
            (-3, 0), (3, 0), (0, -3), (0, 3),
            (-2, -2), (-2, 2), (2, -2), (2, 2),
        ]
        for dx, dy in outline_offsets:
            draw.text(
                (x + dx, y + dy),
                title,
                font=font,
                fill="black",
                anchor="mm",
            )

        draw.text((x, y), title, font=font, fill="white", anchor="mm")

        output_path.parent.mkdir(parents=True, exist_ok=True)
        img.save(str(output_path), "JPEG", quality=95)

        logger.info(
            "Composited thumbnail saved: %s (%dx%d)",
            output_path,
            img.width,
            img.height,
        )

    def _apply_vignette(self, img: Image.Image) -> None:
        """Apply a subtle dark gradient overlay to the bottom of the image."""
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        width, height = img.size
        gradient_start = int(height * 0.5)

        for y_pos in range(gradient_start, height):
            progress = (y_pos - gradient_start) / (height - gradient_start)
            alpha = int(160 * progress)
            draw.rectangle(
                [(0, y_pos), (width, y_pos + 1)],
                fill=(0, 0, 0, alpha),
            )

        img_rgba = img.convert("RGBA")
        composited = Image.alpha_composite(img_rgba, overlay)
        img.paste(composited.convert("RGB"))

    def _load_font(self, size: int = 72) -> ImageFont.FreeTypeFont:
        """Load a bold system font, falling back to the default if unavailable."""
        font_paths = [
            "/System/Library/Fonts/Helvetica.ttc",
            "/System/Library/Fonts/SFNSDisplay.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        ]

        for font_path in font_paths:
            try:
                return ImageFont.truetype(font_path, size=size)
            except (OSError, IOError):
                continue

        logger.warning(
            "No system fonts found, using Pillow default font"
        )
        return ImageFont.load_default()

    def _extract_short_title(self, full_title: str) -> str:
        """Extract the most compelling 2-5 words from a video title."""
        cleaned = re.sub(r"[^\w\s']", "", full_title)
        words = cleaned.split()

        substantive = [
            w for w in words if w.lower() not in _FILLER_WORDS
        ]

        if len(substantive) < 2:
            substantive = words

        selected = substantive[:5]

        if len(selected) < 2 and len(words) >= 2:
            selected = words[:2]

        result = " ".join(selected).upper()
        return result

    async def _download_image(self, url: str) -> bytes:
        """Download image bytes from a URL."""
        logger.info("Downloading thumbnail image from %s", url)

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.get(url)
            response.raise_for_status()

        logger.info("Downloaded %d bytes", len(response.content))
        return response.content
