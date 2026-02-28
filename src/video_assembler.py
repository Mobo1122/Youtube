from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Dict, List

from src.config import PipelineConfig
from src.models import AudioAssets, VideoAssets, VideoClip

logger = logging.getLogger(__name__)

# Tolerance in seconds for considering video/audio durations equal.
_DURATION_TOLERANCE = 0.5


class VideoAssembler:
    """Assembles individual video clips, audio, and subtitles into a final video.

    Pipeline stages:
    1. Concatenate clips with crossfade transitions
    2. Mix narration (primary) + background music at reduced volume
    3. Burn in SRT subtitles (white text, dark outline, bottom third)
    4. Handle duration mismatch between video and audio
    5. Output 1080p H.264/AAC MP4
    6. Create a vertical Shorts version (1080x1920)
    """

    def __init__(self, config: PipelineConfig) -> None:
        self.config = config

    async def assemble(
        self,
        clips: List[VideoClip],
        audio: AudioAssets,
        dirs: Dict[str, Path],
    ) -> VideoAssets:
        """Full assembly pipeline: concat, mix audio, burn subtitles, create shorts.

        Args:
            clips: Ordered list of VideoClip objects (one per segment).
            audio: AudioAssets containing narration, music, SFX, and subtitle paths.
            dirs: Output directory mapping (must include "video").

        Returns:
            VideoAssets with paths to the assembled video and optional shorts.
        """
        video_dir = dirs["video"]

        # Stage 1: Concatenate clips with crossfade transitions
        concat_path = video_dir / "concat.mp4"
        await self._concatenate_clips(clips, concat_path)

        # Stage 2: Mix audio (narration + music at reduced volume)
        mixed_path = video_dir / "mixed.mp4"
        await self._mix_audio(concat_path, audio, mixed_path)

        # Stage 3: Burn in subtitles
        assembled_path = video_dir / "assembled.mp4"
        await self._burn_subtitles(mixed_path, audio.subtitle_path, assembled_path)

        # Stage 4: Create Shorts version
        shorts_path = video_dir / "shorts.mp4"
        await self._create_shorts_version(assembled_path, shorts_path)

        # Calculate total duration from clips accounting for crossfade overlap
        crossfade_dur = self.config.ffmpeg.crossfade_duration
        num_transitions = max(0, len(clips) - 1)
        total_video_dur = (
            sum(c.duration_seconds for c in clips) - num_transitions * crossfade_dur
        )

        logger.info(
            "Assembly complete: %s (%.1fs)", assembled_path, total_video_dur
        )

        return VideoAssets(
            assembled_path=assembled_path,
            shorts_path=shorts_path if shorts_path.exists() else None,
            total_duration_seconds=total_video_dur,
        )

    async def _concatenate_clips(
        self, clips: List[VideoClip], output: Path
    ) -> None:
        """Concatenate video clips using ffmpeg xfade filter chain.

        For a single clip, simply copies the file.  For multiple clips, builds
        an xfade filter chain with crossfade transitions between each pair.

        Args:
            clips: Ordered list of VideoClip objects.
            output: Destination path for the concatenated video.
        """
        if not clips:
            raise ValueError("No clips to concatenate")

        if len(clips) == 1:
            # Single clip -- just copy it
            output.write_bytes(clips[0].clip_path.read_bytes())
            logger.info("Single clip copied to %s", output)
            return

        filter_str = self._build_crossfade_filter(clips)

        # Build input arguments: -i clip0.mp4 -i clip1.mp4 ...
        input_args: List[str] = []
        for clip in clips:
            input_args.extend(["-i", str(clip.clip_path)])

        # Determine the final output label from the filter chain
        # For N clips there are N-1 transitions, final label is [vNN]
        final_label = f"v{len(clips) - 1:02d}"

        cmd = [
            "ffmpeg", "-y",
            *input_args,
            "-filter_complex", filter_str,
            "-map", f"[{final_label}]",
            "-c:v", self.config.ffmpeg.video_codec,
            "-pix_fmt", "yuv420p",
            str(output),
        ]

        await self._run_ffmpeg(cmd, "concatenate clips")

    async def _mix_audio(
        self,
        video: Path,
        audio_assets: AudioAssets,
        output: Path,
    ) -> None:
        """Mix narration and background music into the video.

        The narration is at full volume (1.0) and the music is attenuated
        according to the configured music_volume_db.

        Args:
            video: Input video file (video-only or with existing audio).
            audio_assets: AudioAssets with narration and music paths.
            output: Destination path for the mixed output.
        """
        volume_db = self.config.ffmpeg.music_volume_db
        filter_str = self._build_audio_mix_filter(
            narration_index=1, music_index=2, volume_db=volume_db
        )

        cmd = [
            "ffmpeg", "-y",
            "-i", str(video),
            "-i", str(audio_assets.narration_path),
            "-i", str(audio_assets.music_path),
            "-filter_complex", filter_str,
            "-map", "0:v",
            "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", self.config.ffmpeg.audio_codec,
            "-shortest",
            str(output),
        ]

        await self._run_ffmpeg(cmd, "mix audio")

    async def _burn_subtitles(
        self, video: Path, srt_path: Path, output: Path
    ) -> None:
        """Burn SRT subtitles into the video using the ffmpeg subtitles filter.

        Applies white text with a dark outline, positioned at the bottom third
        of the screen (Alignment=2), using the configured font size.

        Args:
            video: Input video file.
            srt_path: Path to the SRT subtitle file.
            output: Destination path for the output video with burned-in subtitles.
        """
        filter_str = self._build_subtitle_filter(srt_path)

        cmd = [
            "ffmpeg", "-y",
            "-i", str(video),
            "-vf", filter_str,
            "-c:v", self.config.ffmpeg.video_codec,
            "-c:a", "copy",
            str(output),
        ]

        await self._run_ffmpeg(cmd, "burn subtitles")

    async def _create_shorts_version(
        self, video: Path, output: Path
    ) -> None:
        """Create a vertical (1080x1920) Shorts version from the most engaging segment.

        Crops the center of the video to 9:16 aspect ratio, scales to 1080x1920,
        and takes the first 60 seconds (or less if the video is shorter).

        Args:
            video: Input assembled video file.
            output: Destination path for the Shorts video.
        """
        # Crop to vertical 9:16 from center, then scale to shorts resolution
        crop_filter = "crop=ih*9/16:ih,scale=1080:1920"

        cmd = [
            "ffmpeg", "-y",
            "-i", str(video),
            "-t", "60",  # Shorts max 60 seconds
            "-vf", crop_filter,
            "-c:v", self.config.ffmpeg.video_codec,
            "-c:a", self.config.ffmpeg.audio_codec,
            str(output),
        ]

        await self._run_ffmpeg(cmd, "create shorts version")

    def _duration_strategy(
        self, video_dur: float, audio_dur: float
    ) -> Dict[str, object]:
        """Determine how to handle a duration mismatch between video and audio.

        Args:
            video_dur: Total video duration in seconds.
            audio_dur: Total audio duration in seconds.

        Returns:
            Dict with keys:
                - "action": "loop" (video too short), "trim" (video too long),
                  or "none" (durations match within tolerance).
                - "target_duration": The desired final duration in seconds.
        """
        diff = video_dur - audio_dur

        if abs(diff) <= _DURATION_TOLERANCE:
            return {"action": "none", "target_duration": audio_dur}
        elif diff < 0:
            # Video is shorter than audio -- loop last clip
            return {"action": "loop", "target_duration": audio_dur}
        else:
            # Video is longer than audio -- trim video
            return {"action": "trim", "target_duration": audio_dur}

    def _build_crossfade_filter(self, clips: List[VideoClip]) -> str:
        """Build an FFmpeg xfade filter chain for concatenating clips with crossfades.

        For N clips, produces N-1 xfade transitions chained together.
        Each transition uses the configured crossfade duration.

        Example for 3 clips (each 5s, crossfade 0.5s):
            [0:v][1:v]xfade=transition=fade:duration=0.5:offset=4.5[v01];
            [v01][2:v]xfade=transition=fade:duration=0.5:offset=9.0[v02]

        Args:
            clips: Ordered list of VideoClip objects.

        Returns:
            The complete filter_complex string, or "" if only one clip.
        """
        if len(clips) <= 1:
            return ""

        crossfade_dur = self.config.ffmpeg.crossfade_duration
        filters: List[str] = []

        # Running total of the accumulated output duration (after transitions)
        accumulated_dur = clips[0].duration_seconds

        for i in range(1, len(clips)):
            # The input label for the left side of the transition
            if i == 1:
                left_label = "[0:v]"
            else:
                left_label = f"[v{i - 1:02d}]"

            right_label = f"[{i}:v]"
            out_label = f"[v{i:02d}]"

            # Offset is where the crossfade starts (end of accumulated minus crossfade)
            offset = accumulated_dur - crossfade_dur

            transition = (
                f"{left_label}{right_label}xfade=transition=fade"
                f":duration={crossfade_dur}:offset={offset}{out_label}"
            )
            filters.append(transition)

            # After this transition, the accumulated duration grows by the new
            # clip's duration minus the crossfade overlap
            accumulated_dur += clips[i].duration_seconds - crossfade_dur

        return ";".join(filters)

    def _build_audio_mix_filter(
        self,
        narration_index: int,
        music_index: int,
        volume_db: float,
    ) -> str:
        """Build an FFmpeg audio mix filter combining narration and music.

        The narration is at full volume (1.0).  The music volume is converted
        from dB to a linear scale: linear = 10^(dB/20).

        Args:
            narration_index: Input stream index for narration audio.
            music_index: Input stream index for background music.
            volume_db: Music volume in dB (e.g., -20.0).

        Returns:
            The audio filter_complex string.
        """
        # Convert dB to linear scale
        music_volume = round(10 ** (volume_db / 20), 4)

        filter_str = (
            f"[{narration_index}:a]volume=1.0[narr];"
            f"[{music_index}:a]volume={music_volume}[music];"
            f"[narr][music]amix=inputs=2:duration=first[aout]"
        )

        return filter_str

    def _build_subtitle_filter(self, srt_path: Path) -> str:
        """Build an FFmpeg subtitles filter string.

        Produces white text with a dark outline, positioned at the bottom third
        of the screen (Alignment=2), using the configured font size.

        Args:
            srt_path: Path to the SRT subtitle file.

        Returns:
            The subtitles filter string for use with -vf.
        """
        font_size = self.config.ffmpeg.subtitle_font_size

        # Escape single quotes and colons in the path for ffmpeg
        escaped_path = str(srt_path).replace("\\", "/").replace("'", "\\'")

        filter_str = (
            f"subtitles='{escaped_path}'"
            f":force_style='FontSize={font_size},"
            f"PrimaryColour=&HFFFFFF,"
            f"OutlineColour=&H000000,"
            f"Outline=2,"
            f"Alignment=2'"
        )

        return filter_str

    async def _run_ffmpeg(self, cmd: List[str], description: str) -> None:
        """Run an ffmpeg command as a subprocess.

        Uses asyncio.create_subprocess_exec with an explicit argument list
        to avoid shell injection.

        Args:
            cmd: The full ffmpeg command as a list of arguments.
            description: Human-readable description of what this ffmpeg call does.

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
