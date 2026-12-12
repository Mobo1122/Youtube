from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Dict, List

import httpx

try:
    import fal_client
except ImportError:  # pragma: no cover
    fal_client = None  # type: ignore[assignment]

from src.config import PipelineConfig
from src.models import ScriptSegment, VideoClip, VideoScript
from src.studio.cost_sink import record_cost

logger = logging.getLogger(__name__)

# Estimated cost per FLUX.1 Schnell image generation
COST_PER_IMAGE_USD = 0.003

def _ken_burns_effect(segment_index: int, duration: float, fps: int = 30) -> dict:
    """Compute Ken Burns zoompan parameters scaled to clip duration.

    The zoom rate is calculated so the effect reaches its target zoom
    exactly at the end of the clip, regardless of duration.
    """
    total_frames = int(duration * fps)
    # Zoom rate to reach ~1.4x over the full clip
    zoom_rate = 0.4 / max(total_frames, 1)
    # Slightly lower for combined zoom+pan effects
    combo_rate = 0.3 / max(total_frames, 1)

    effects = [
        {"name": "zoom_in_center",
         "z": f"min(zoom+{zoom_rate:.10f},1.4)",
         "x": "iw/2-(iw/zoom/2)",
         "y": "ih/2-(ih/zoom/2)"},
        {"name": "zoom_out_center",
         "z": f"if(lte(zoom,1.0),1.4,max(zoom-{zoom_rate:.10f},1.0))",
         "x": "iw/2-(iw/zoom/2)",
         "y": "ih/2-(ih/zoom/2)"},
        {"name": "pan_left_to_right",
         "z": "1.3",
         "x": f"(iw-iw/zoom)*(on/{total_frames})",
         "y": "ih/2-(ih/zoom/2)"},
        {"name": "pan_right_to_left",
         "z": "1.3",
         "x": f"(iw-iw/zoom)*(1-on/{total_frames})",
         "y": "ih/2-(ih/zoom/2)"},
        {"name": "zoom_in_pan_right",
         "z": f"min(zoom+{combo_rate:.10f},1.35)",
         "x": f"(iw-iw/zoom)*(on/{total_frames})",
         "y": "ih/2-(ih/zoom/2)"},
        {"name": "zoom_in_upper_left",
         "z": f"min(zoom+{zoom_rate:.10f},1.4)",
         "x": "0",
         "y": "0"},
    ]
    return effects[segment_index % len(effects)]


class VideoGenerator:
    """Generates video clips for each script segment using AI images + Ken Burns animation.

    Pipeline per segment:
    1. Generate image via FAL FLUX.1 Schnell API
    2. Animate with Ken Burns (zoompan) effect to exact segment duration
    3. Falls back to gradient background + Ken Burns when API fails
    """

    def __init__(self, config: PipelineConfig, video_id: str | None = None) -> None:
        self.config = config
        if config.fal.api_key and not os.environ.get("FAL_KEY"):
            os.environ["FAL_KEY"] = config.fal.api_key
        # video_id is optional so stage-level CLI callers still work
        self.video_id = video_id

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
            if segment.segment_type == "cta":
                logger.info(
                    "Skipping clip generation for CTA segment %d",
                    segment.segment_index,
                )
                continue

            # Resume support: skip clips already rendered on disk
            clip_path = (
                dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
            )
            if clip_path.exists() and clip_path.stat().st_size > 0:
                actual_duration = await self._probe_duration(clip_path)
                if actual_duration is None:
                    logger.warning(
                        "Clip %d exists but is corrupt (ffprobe failed), deleting and regenerating",
                        segment.segment_index,
                    )
                    clip_path.unlink()
                else:
                    logger.info(
                        "Clip %d already exists, skipping generation (%.1fs, %d bytes)",
                        segment.segment_index,
                        actual_duration,
                        clip_path.stat().st_size,
                    )
                    clips.append(VideoClip(
                        segment_index=segment.segment_index,
                        clip_path=clip_path,
                        duration_seconds=actual_duration,
                        is_fallback=False,
                        cost_usd=0.0,
                    ))
                    continue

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
        """Generate a clip: AI image + Ken Burns animation.

        1. Call FAL FLUX.1 Schnell to generate an image from the visual description
        2. Download the image
        3. Animate with Ken Burns effect matching segment duration

        Args:
            segment: The script segment with visual_description as the prompt.
            dirs: Output directory mapping (must include "video_clips").

        Returns:
            VideoClip with the animated clip path.

        Raises:
            RuntimeError: If fal_client is not available.
            Exception: Any error from the FAL API call or download.
        """
        if fal_client is None:
            raise RuntimeError("fal_client is not installed")

        image_path = (
            dirs["video_clips"] / f"img_{segment.segment_index:03d}.jpeg"
        )
        clip_path = (
            dirs["video_clips"] / f"clip_{segment.segment_index:03d}.mp4"
        )

        logger.info(
            "Calling FAL FLUX.1 Schnell for segment %d",
            segment.segment_index,
        )

        result = await fal_client.run_async(
            self.config.fal.image_model,
            arguments={
                "prompt": (
                    "Dark navy blue background with subtle star particles, "
                    "muted vintage color palette (gold, cream, dusty blue, amber), "
                    "calm premium aesthetic. "
                    + segment.visual_description
                ),
                "image_size": "landscape_16_9",
                "num_images": 1,
                "output_format": "jpeg",
            },
        )

        images = result.get("images") or []
        if not images:
            raise RuntimeError(
                f"FAL returned no images for segment {segment.segment_index}"
            )
        image_url = images[0]["url"]
        logger.info(
            "FAL returned image URL for segment %d: %s",
            segment.segment_index,
            image_url,
        )

        await self._download_file(image_url, image_path)

        duration = segment.duration_estimate_seconds
        await self._animate_image(
            image_path, clip_path, duration, segment.segment_index
        )

        actual_duration = await self._probe_duration(clip_path)

        # Record FAL image-generation cost to the studio ledger
        record_cost(
            self.video_id,
            stage="video_clip_generation",
            provider="fal",
            units=1.0,
            unit_type="images",
            cost_usd=COST_PER_IMAGE_USD,
        )

        return VideoClip(
            segment_index=segment.segment_index,
            clip_path=clip_path,
            duration_seconds=actual_duration,
            is_fallback=False,
            cost_usd=COST_PER_IMAGE_USD,
        )

    async def _fallback_clip(
        self, segment: ScriptSegment, dirs: Dict[str, Path]
    ) -> VideoClip:
        """Create a Ken Burns clip on a gradient background via ffmpeg.

        Tries the FFmpeg gradients filter for a smooth dark gradient.
        Falls back to a solid color if gradients is unavailable.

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
        total_frames = int(duration * fps)
        effect = _ken_burns_effect(segment.segment_index, duration, fps)
        x_expr = effect["x"]
        y_expr = effect["y"]

        # Generate at 3840x2160 so zoompan has pixel headroom for panning
        src_w, src_h = 3840, 2160
        zoompan = (
            f"zoompan=z='{effect['z']}':x='{x_expr}':y='{y_expr}'"
            f":d={total_frames}:s=1920x1080:fps={fps}"
        )

        # Try gradient background first
        gradient_cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi",
            "-i", f"gradients=c0=0x0a0a2e:c1=0x1a0a3e:s={src_w}x{src_h}:d={duration}:r={fps}",
            "-vf", zoompan,
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-t", str(duration),
            str(clip_path),
        ]

        logger.info(
            "Creating fallback clip for segment %d (%.1fs)",
            segment.segment_index,
            duration,
        )

        try:
            await self._run_ffmpeg(
                gradient_cmd,
                f"fallback gradient for segment {segment.segment_index}",
            )
        except (RuntimeError, OSError):
            logger.warning(
                "Gradient filter unavailable, falling back to solid color "
                "for segment %d",
                segment.segment_index,
            )
            # Solid color fallback
            solid_cmd = [
                "ffmpeg", "-y",
                "-f", "lavfi",
                "-i",
                f"color=c=0x0a0a2e:s={src_w}x{src_h}:d={duration}:r={fps}",
                "-vf", zoompan,
                "-c:v", "libx264",
                "-pix_fmt", "yuv420p",
                "-t", str(duration),
                str(clip_path),
            ]

            await self._run_ffmpeg(
                solid_cmd,
                f"fallback solid for segment {segment.segment_index}",
            )

        actual_duration = await self._probe_duration(clip_path)

        return VideoClip(
            segment_index=segment.segment_index,
            clip_path=clip_path,
            duration_seconds=actual_duration,
            is_fallback=True,
            cost_usd=0.0,
        )

    async def _animate_image(
        self,
        image_path: Path,
        clip_path: Path,
        duration: float,
        segment_index: int,
    ) -> None:
        """Render a still image as a video clip — no animation.

        Sleep content viewers' eyes are closed; the prior Ken Burns zoompan
        added 5-10 minutes of ffmpeg work per clip for no visible benefit.
        We now letterbox the image to 1920x1080 and let x264's stillimage
        tune compress the static frames into a tiny mp4 in seconds.

        Args:
            image_path: Path to the source image (JPEG).
            clip_path: Output path for the clip.
            duration: Target clip duration in seconds.
            segment_index: Kept for log labeling; no longer drives animation.

        Raises:
            RuntimeError: If ffmpeg exits with a non-zero return code.
        """
        scale_filter = (
            "scale=1920:1080:force_original_aspect_ratio=decrease,"
            "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )

        cmd = [
            "ffmpeg", "-y",
            "-loop", "1",
            "-i", str(image_path),
            "-vf", scale_filter,
            "-c:v", "libx264",
            "-preset", "fast",
            "-tune", "stillimage",
            "-pix_fmt", "yuv420p",
            "-r", "30",
            "-t", str(duration),
            str(clip_path),
        ]

        await self._run_ffmpeg(
            cmd, f"render segment {segment_index} (static)"
        )

    async def _run_ffmpeg(self, cmd: List[str], description: str) -> None:
        """Run an ffmpeg command as a subprocess.

        Args:
            cmd: The full ffmpeg command as a list of arguments.
            description: Human-readable description for logging.

        Raises:
            RuntimeError: If ffmpeg exits with a non-zero return code.
        """
        logger.info("Running ffmpeg: %s", description)
        logger.debug("ffmpeg command: %s", " ".join(cmd))

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            logger.error(
                "ffmpeg %s failed (rc=%d): %s",
                description,
                process.returncode,
                stderr.decode(),
            )
            raise RuntimeError(
                f"ffmpeg {description} failed: {stderr.decode()}"
            )

        logger.info("ffmpeg %s complete", description)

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

    async def _probe_duration(self, path: Path) -> float | None:
        """Probe the actual duration of a video file using ffprobe.

        Args:
            path: Path to the video file.

        Returns:
            Duration in seconds, or None if the file is corrupt/unreadable.
        """
        cmd = [
            "ffprobe", "-v", "quiet",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await process.communicate()
            if process.returncode != 0:
                logger.warning("ffprobe returned %d for %s", process.returncode, path)
                return None
            duration = float(stdout.decode().strip())
            logger.info("Probed duration for %s: %.2fs", path.name, duration)
            return duration
        except (ValueError, OSError) as exc:
            logger.warning("Failed to probe %s: %s", path, exc)
            return None

    def _backoff_delay(self, attempt: int) -> float:
        """Calculate exponential backoff delay for a retry attempt.

        Formula: min(2^attempt * 2, 60)

        Args:
            attempt: Zero-based attempt number.

        Returns:
            Delay in seconds, capped at 60.
        """
        return float(min(2**attempt * 2, 60))
