from __future__ import annotations

import asyncio
import hashlib
import logging
from pathlib import Path
from typing import Dict, List

from elevenlabs.client import AsyncElevenLabs

from src.config import ChannelConfig, PipelineConfig
from src.models import AudioAssets, ScriptSegment, VideoScript
from src.studio.cost_sink import record_cost

logger = logging.getLogger(__name__)

# ElevenLabs default TTS rate (approx): $30 per 1M chars on standard plans.
_ELEVENLABS_USD_PER_CHAR = 30.0 / 1_000_000


class AudioProducer:
    """Produces all audio assets for a video: narration, music, SFX, and subtitles."""

    def __init__(self, config: PipelineConfig, video_id: str | None = None) -> None:
        self.config = config
        self.client = AsyncElevenLabs(api_key=config.elevenlabs.api_key)
        # video_id is optional so stage-level CLI callers still work
        self.video_id = video_id

    async def produce(
        self, script: VideoScript, dirs: Dict[str, Path], channel: ChannelConfig
    ) -> AudioAssets:
        """Orchestrate production of narration, music, SFX, and SRT subtitles.

        Args:
            script: The video script with all segments.
            dirs: Output directory mapping (must include "audio", "audio_segments", "audio_sfx").
            channel: Channel-specific configuration.

        Returns:
            AudioAssets with paths to all produced audio files.
        """
        voice_id = channel.voice_id or self.config.elevenlabs.default_voice_id

        # Run narration, music, and SFX production concurrently
        narration_segments, music_path, sfx_paths = await asyncio.gather(
            self._produce_narration(script, dirs, voice_id),
            self._produce_music(script, dirs, channel),
            self._produce_sfx(script, dirs, channel),
        )

        # Concatenate narration segments into a single file
        narration_path = dirs["audio"] / "narration.mp3"
        await self._concatenate_audio_files(narration_segments, narration_path)

        # Generate SRT subtitles
        srt_content = self._generate_srt(script.script_segments)
        subtitle_path = dirs["audio"] / "subtitles.srt"
        subtitle_path.write_text(srt_content, encoding="utf-8")
        logger.info("Subtitles saved to %s", subtitle_path)

        total_duration = await self._probe_audio_duration(narration_path)

        # Probe actual duration of each narration segment for accurate chapters
        segment_durations = []
        for seg_path in narration_segments:
            dur = await self._probe_audio_duration(seg_path)
            segment_durations.append(dur)
        logger.info(
            "Actual segment durations: total=%.1fs across %d segments",
            sum(segment_durations), len(segment_durations),
        )

        return AudioAssets(
            narration_path=narration_path,
            narration_segment_paths=narration_segments,
            music_path=music_path,
            sfx_paths=sfx_paths,
            subtitle_path=subtitle_path,
            total_duration_seconds=total_duration,
            segment_durations=segment_durations,
        )

    async def _produce_narration(
        self, script: VideoScript, dirs: Dict[str, Path], voice_id: str
    ) -> List[Path]:
        """Generate TTS audio for each script segment.

        Args:
            script: The video script.
            dirs: Must include "audio_segments" key.
            voice_id: ElevenLabs voice ID for TTS.

        Returns:
            List of paths to individual narration segment MP3 files.
        """
        segment_paths: List[Path] = []

        for segment in script.script_segments:
            segment_path = (
                dirs["audio_segments"]
                / f"segment_{segment.segment_index:03d}.mp3"
            )

            # Resume support: skip segments already generated on disk
            if segment_path.exists() and segment_path.stat().st_size > 0:
                logger.info(
                    "Segment %d already exists, skipping TTS (%d bytes)",
                    segment.segment_index,
                    segment_path.stat().st_size,
                )
                segment_paths.append(segment_path)
                continue

            logger.info(
                "Generating TTS for segment %d (%d chars)",
                segment.segment_index,
                len(segment.narration_text),
            )

            audio_bytes = await self._tts_segment(
                segment.narration_text, voice_id
            )
            segment_path.write_bytes(audio_bytes)
            segment_paths.append(segment_path)

            # Record TTS cost (chars × rate) to the studio ledger
            char_count = len(segment.narration_text)
            record_cost(
                self.video_id,
                stage="audio_production",
                provider="elevenlabs",
                units=float(char_count),
                unit_type="chars",
                cost_usd=char_count * _ELEVENLABS_USD_PER_CHAR,
            )

            logger.info(
                "Segment %d saved to %s (%d bytes)",
                segment.segment_index,
                segment_path,
                len(audio_bytes),
            )

        return segment_paths

    async def _tts_segment(self, text: str, voice_id: str) -> bytes:
        """Convert text to speech using ElevenLabs API.

        Args:
            text: The narration text to convert.
            voice_id: ElevenLabs voice ID.

        Returns:
            Raw audio bytes (MP3).
        """
        audio_iter = self.client.text_to_speech.convert(
            text=text,
            voice_id=voice_id,
            model_id=self.config.elevenlabs.model,
            output_format=self.config.elevenlabs.output_format,
        )

        chunks: List[bytes] = []
        async for chunk in audio_iter:
            chunks.append(chunk)

        return b"".join(chunks)

    async def _produce_music(
        self,
        script: VideoScript,
        dirs: Dict[str, Path],
        channel: ChannelConfig,
    ) -> Path:
        """Generate background music using ElevenLabs Music API.

        Args:
            script: The video script (used for duration calculation).
            dirs: Must include "audio" key.
            channel: Channel config (used for music_style).

        Returns:
            Path to the generated music MP3 file.
        """
        music_path = dirs["audio"] / "music.mp3"

        # Resume support: skip if music already generated
        if music_path.exists() and music_path.stat().st_size > 0:
            logger.info("Music already exists, skipping generation (%d bytes)", music_path.stat().st_size)
            return music_path

        # Calculate music duration from script, capped at 300 seconds (300,000 ms)
        total_seconds = sum(
            seg.duration_estimate_seconds for seg in script.script_segments
        )
        music_length_ms = min(int(total_seconds * 1000), 300_000)

        prompt = f"{channel.music_style} background music for a YouTube video"

        logger.info(
            "Generating music: style=%s, duration=%dms",
            channel.music_style,
            music_length_ms,
        )

        try:
            music_iter = self.client.music.compose(
                prompt=prompt,
                music_length_ms=music_length_ms,
                force_instrumental=True,
                output_format=self.config.elevenlabs.output_format,
            )

            chunks: List[bytes] = []
            async for chunk in music_iter:
                chunks.append(chunk)
            audio_bytes = b"".join(chunks)

            music_path.write_bytes(audio_bytes)
            logger.info("Music saved to %s (%d bytes)", music_path, len(audio_bytes))
        except Exception as exc:
            logger.warning(
                "Music generation failed (may require paid ElevenLabs plan): %s. "
                "Creating silent placeholder.",
                exc,
            )
            # Write a minimal silent MP3 placeholder
            music_path.write_bytes(b"")

        return music_path

    async def _produce_sfx(
        self,
        script: VideoScript,
        dirs: Dict[str, Path],
        channel: ChannelConfig,
    ) -> List[Path]:
        """Generate sound effects for segments that have sfx_description.

        Uses a hash-based cache per channel to avoid regenerating identical SFX.

        Args:
            script: The video script.
            dirs: Must include "audio_sfx" key.
            channel: Channel config (sfx_enabled flag, name for cache key).

        Returns:
            List of paths to generated SFX MP3 files.
        """
        if not channel.sfx_enabled:
            logger.info("SFX disabled for channel %s", channel.name)
            return []

        sfx_paths: List[Path] = []

        for segment in script.script_segments:
            if not segment.sfx_description:
                continue

            # Cache key based on channel name + sfx description
            cache_key = hashlib.sha256(
                f"{channel.name}:{segment.sfx_description}".encode()
            ).hexdigest()[:12]

            sfx_path = (
                dirs["audio_sfx"]
                / f"sfx_{segment.segment_index:03d}_{cache_key}.mp3"
            )

            # Use cached version if it exists
            if sfx_path.exists():
                logger.info(
                    "Using cached SFX for segment %d: %s",
                    segment.segment_index,
                    sfx_path,
                )
                sfx_paths.append(sfx_path)
                continue

            logger.info(
                "Generating SFX for segment %d: %s",
                segment.segment_index,
                segment.sfx_description,
            )

            try:
                sfx_iter = self.client.text_to_sound_effects.convert(
                    text=segment.sfx_description,
                    duration_seconds=min(segment.duration_estimate_seconds, 5.0),
                    prompt_influence=0.5,
                )

                sfx_chunks: List[bytes] = []
                async for chunk in sfx_iter:
                    sfx_chunks.append(chunk)

                sfx_path.write_bytes(b"".join(sfx_chunks))
                sfx_paths.append(sfx_path)
            except Exception as exc:
                logger.warning(
                    "SFX generation failed for segment %d: %s. Skipping.",
                    segment.segment_index,
                    exc,
                )
                continue

            logger.info(
                "SFX for segment %d saved to %s",
                segment.segment_index,
                sfx_path,
            )

        return sfx_paths

    def _generate_srt(self, segments: List[ScriptSegment]) -> str:
        """Build an SRT subtitle file from segment durations.

        Each segment becomes one SRT entry with sequential numbering,
        timestamps derived from cumulative durations, and the narration
        text as the subtitle content.

        Args:
            segments: Ordered list of script segments.

        Returns:
            Complete SRT file content as a string.
        """
        blocks: List[str] = []
        current_time = 0.0

        for i, segment in enumerate(segments):
            entry_number = i + 1
            start_ts = self._format_srt_timestamp(current_time)
            end_time = current_time + segment.duration_estimate_seconds
            end_ts = self._format_srt_timestamp(end_time)

            block = f"{entry_number}\n{start_ts} --> {end_ts}\n{segment.narration_text}"
            blocks.append(block)

            current_time = end_time

        return "\n\n".join(blocks) + "\n"

    def _format_srt_timestamp(self, seconds: float) -> str:
        """Format a time value in seconds as an SRT timestamp.

        Args:
            seconds: Time in seconds (e.g., 125.75).

        Returns:
            Formatted string in HH:MM:SS,mmm format (e.g., "00:02:05,750").
        """
        total_seconds = int(seconds)
        milliseconds = int(round((seconds - total_seconds) * 1000))

        # Handle edge case where rounding pushes ms to 1000
        if milliseconds >= 1000:
            total_seconds += 1
            milliseconds = 0

        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        secs = total_seconds % 60

        return f"{hours:02d}:{minutes:02d}:{secs:02d},{milliseconds:03d}"

    async def _concatenate_audio_files(
        self, paths: List[Path], output: Path
    ) -> None:
        """Concatenate multiple audio files into one using ffmpeg concat demuxer.

        Args:
            paths: Ordered list of audio file paths to concatenate.
            output: Destination path for the concatenated output.
        """
        if not paths:
            logger.warning("No audio files to concatenate")
            return

        if len(paths) == 1:
            # Single file, just copy it
            output.write_bytes(paths[0].read_bytes())
            return

        # Create a temporary concat list file for ffmpeg
        concat_list = output.parent / "concat_list.txt"
        try:
            lines = [f"file '{path.resolve()}'" for path in paths]
            concat_list.write_text("\n".join(lines), encoding="utf-8")

            cmd = [
                "ffmpeg",
                "-y",
                "-f", "concat",
                "-safe", "0",
                "-i", str(concat_list),
                "-c", "copy",
                str(output),
            ]

            logger.info("Concatenating %d audio files into %s", len(paths), output)

            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()

            if process.returncode != 0:
                logger.error(
                    "ffmpeg concat failed (rc=%d): %s",
                    process.returncode,
                    stderr.decode(),
                )
                raise RuntimeError(
                    f"ffmpeg concatenation failed: {stderr.decode()}"
                )

            logger.info("Concatenated audio saved to %s", output)

        finally:
            if concat_list.exists():
                concat_list.unlink()

    async def _probe_audio_duration(self, path: Path) -> float:
        """Probe the actual duration of an audio file using ffprobe."""
        cmd = [
            "ffprobe", "-v", "quiet",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ]
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        raw = stdout.decode().strip()
        if process.returncode != 0 or not raw or raw == "N/A":
            raise RuntimeError(f"ffprobe failed for {path}: {stderr.decode()}")
        duration = float(raw)
        logger.info("Probed audio duration: %s = %.2fs", path.name, duration)
        return duration
