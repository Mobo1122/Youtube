from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Dict, List

import httpx

try:
    import fal_client
except ImportError:  # pragma: no cover
    fal_client = None  # type: ignore[assignment]

from src.config import PipelineConfig
from src.models import ScriptSegment, VideoClip, VideoScript

logger = logging.getLogger(__name__)

# Estimated cost per Kling video clip generation
COST_PER_CLIP_USD = 0.10


class VideoGenerator:
    """Generates video clips for each script segment using FAL Kling 2.1 API.

    Falls back to a Ken Burns zoom effect on a solid color frame when the API
    is unavailable or returns errors after retrying.
    """

    def __init__(self, config: PipelineConfig) -> None:
        self.config = config

    async def generate_all_clips(
        self, script: VideoScript, dirs: Dict[str, Path]
    ) -> List[VideoClip]:
        """Generate a video clip for every segment in the script.

        Iterates segments sequentially, using retry logic with exponential
        backoff.  Falls back to Ken Burns if all retries fail.

        Args:
            script: The video script containing all segments.
            dirs: Output directory mapping (must include "video_clips").

        Returns:
            Ordered list of VideoClip objects, one per segment.
        """
        clips: List[VideoClip] = []

        for segment in script.script_segments:
            logger.info(
                "Generating clip for segment %d: %s",
                segment.segment_index,
                segment.visual_description[:80],
            )
            clip = await self._generate_clip_with_retry(segment, dirs)
            clips.append(clip)
            logger.info(
                "Clip %d ready: fallback=%s, cost=$%.2f",
                clip.segment_index,
                clip.is_fallback,
                clip.cost_usd,
            )

        return clips

    async def _generate_clip_with_retry(
        self, segment: ScriptSegment, dirs: Dict[str, Path]
    ) -> VideoClip:
        """Attempt to generate a clip with exponential backoff retries.

        After exhausting all retries, falls back to a Ken Burns clip.

        Args:
            segment: The script segment to generate a clip for.
            dirs: Output directory mapping.

        Returns:
            VideoClip from the API or a fallback Ken Burns clip.
        """
        max_retries = self.config.fal.max_retries

        for attempt in range(max_retries):
            try:
                return await self._generate_clip(segment, dirs)
            except Exception as exc:
                delay = self._backoff_delay(attempt)
                logger.warning(
                    "Clip generation failed for segment %d (attempt %d/%d): %s. "
                    "Retrying in %.1fs...",
                    segment.segment_index,
                    attempt + 1,
                    max_retries,
                    exc,
                    delay,
                )
                if attempt < max_retries - 1:
                    await asyncio.sleep(delay)

        logger.warning(
            "All %d retries exhausted for segment %d, using fallback.",
            max_retries,
            segment.segment_index,
        )
        return await self._fallback_clip(segment, dirs)

    async def _generate_clip(
        self, segment: ScriptSegment, dirs: Dict[str, Path]
    ) -> VideoClip:
        """Generate a single clip using the FAL Kling 2.1 API.

        Args:
            segment: The script segment with visual_description as the prompt.
            dirs: Output directory mapping (must include "video_clips").

        Returns:
            VideoClip with the downloaded clip path.

        Raises:
            RuntimeError: If fal_client is not available.
            Exception: Any error from the FAL API call or download.
        """
        if fal_client is None:
            raise RuntimeError("fal_client is not installed")

        clip_path = (
            dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
        )

        logger.info(
            "Calling FAL Kling API for segment %d", segment.segment_index
        )

        result = await fal_client.run_async(
            self.config.fal.kling_model,
            arguments={
                "prompt": segment.visual_description,
                "duration": self.config.fal.clip_duration,
                "aspect_ratio": "16:9",
                "negative_prompt": "blur, distort, low quality, text, watermark",
            },
        )

        video_url = result["video"]["url"]
        logger.info(
            "FAL returned video URL for segment %d: %s",
            segment.segment_index,
            video_url,
        )

        await self._download_file(video_url, clip_path)

        return VideoClip(
            segment_index=segment.segment_index,
            clip_path=clip_path,
            duration_seconds=segment.duration_estimate_seconds,
            is_fallback=False,
            cost_usd=COST_PER_CLIP_USD,
        )

    async def _fallback_clip(
        self, segment: ScriptSegment, dirs: Dict[str, Path]
    ) -> VideoClip:
        """Create a Ken Burns zoom effect on a solid color frame via ffmpeg.

        Produces a simple animated clip with a slow zoom (zoompan filter) on
        a solid dark-blue background.  This is used when the AI video API
        is unavailable.

        Args:
            segment: The script segment (used for duration and index).
            dirs: Output directory mapping (must include "video_clips").

        Returns:
            VideoClip marked with is_fallback=True and zero cost.
        """
        clip_path = (
            dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
        )
        duration = segment.duration_estimate_seconds
        fps = 30

        # Generate a solid dark-blue frame with zoompan for Ken Burns effect
        cmd = [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i",
            (
                f"color=c=0x1a1a2e:s=1920x1080:d={duration}:r={fps},"
                f"zoompan=z='min(zoom+0.0015,1.5)':x='iw/2-(iw/zoom/2)':"
                f"y='ih/2-(ih/zoom/2)':d={int(duration * fps)}:s=1920x1080:fps={fps}"
            ),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-t", str(duration),
            str(clip_path),
        ]

        logger.info(
            "Creating fallback Ken Burns clip for segment %d (%.1fs)",
            segment.segment_index,
            duration,
        )

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            logger.error(
                "ffmpeg fallback failed (rc=%d): %s",
                process.returncode,
                stderr.decode(),
            )
            raise RuntimeError(
                f"ffmpeg Ken Burns fallback failed: {stderr.decode()}"
            )

        logger.info("Fallback clip saved to %s", clip_path)

        return VideoClip(
            segment_index=segment.segment_index,
            clip_path=clip_path,
            duration_seconds=duration,
            is_fallback=True,
            cost_usd=0.0,
        )

    async def _download_file(self, url: str, dest: Path) -> None:
        """Download a file from a URL to a local path using httpx.

        Args:
            url: The remote URL to download from.
            dest: The local file path to write to.
        """
        logger.info("Downloading %s -> %s", url, dest)

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                with open(dest, "wb") as f:
                    async for chunk in response.aiter_bytes(chunk_size=8192):
                        f.write(chunk)

        logger.info(
            "Download complete: %s (%d bytes)", dest, dest.stat().st_size
        )

    def _backoff_delay(self, attempt: int) -> float:
        """Calculate exponential backoff delay for a retry attempt.

        Formula: min(2^attempt * 2, 60)

        Args:
            attempt: Zero-based attempt number.

        Returns:
            Delay in seconds, capped at 60.
        """
        return float(min(2**attempt * 2, 60))
