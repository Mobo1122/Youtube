from __future__ import annotations

import asyncio
import hashlib
import logging
import random
import re
from pathlib import Path
from typing import Dict, List, Optional

from elevenlabs.client import AsyncElevenLabs
from openai import AsyncOpenAI

from src.config import ChannelConfig, PipelineConfig
from src.models import AudioAssets, ScriptSegment, VideoScript
from src.studio.cost_sink import record_cost

logger = logging.getLogger(__name__)

# Approximate TTS rates (USD per character).
# ElevenLabs: ~$30 per 1M chars on standard plans.
# OpenAI tts-1-hd: $30 per 1M chars; tts-1: $15 per 1M chars.
_ELEVENLABS_USD_PER_CHAR = 30.0 / 1_000_000
_OPENAI_TTS_HD_USD_PER_CHAR = 30.0 / 1_000_000
_OPENAI_TTS_SD_USD_PER_CHAR = 15.0 / 1_000_000


class AudioProducer:
    """Produces all audio assets for a video: narration, music, SFX, and subtitles."""

    def __init__(self, config: PipelineConfig, video_id: str | None = None) -> None:
        self.config = config
        self.client = AsyncElevenLabs(
            api_key=config.elevenlabs.api_key,
            timeout=config.elevenlabs.tts_timeout_seconds,
        )
        # video_id is optional so stage-level CLI callers still work
        self.video_id = video_id
        self._provider = self._resolve_provider(config)
        self._use_openai = self._provider == "openai"
        # kokoro_onnx.Kokoro instance, loaded on first use (~100MB of weights).
        self._kokoro = None
        self.openai_client: Optional[AsyncOpenAI] = None
        if self._use_openai:
            self.openai_client = AsyncOpenAI(
                api_key=config.openai.api_key,
                timeout=config.openai.tts_timeout_seconds,
            )
            logger.info("OpenAI TTS enabled (model=%s)", config.openai.model)
        elif self._provider == "kokoro":
            logger.info("Kokoro local TTS enabled (model=%s)", config.kokoro.model_path)
        else:
            logger.info("OpenAI TTS not configured; using ElevenLabs for TTS")
        # Outer asyncio.wait_for cap. Belt-and-braces against SDKs that
        # don't honor their own timeout on socket-level hangs. Set 30s
        # above the SDK timeout so the SDK's typed exception wins when
        # both fire on a real timeout.
        self._tts_outer_timeout = max(
            config.openai.tts_timeout_seconds,
            config.elevenlabs.tts_timeout_seconds,
        ) + 30.0

    @staticmethod
    def _resolve_provider(config: PipelineConfig) -> str:
        if config.tts_provider != "auto":
            return config.tts_provider
        return "openai" if config.openai.api_key else "elevenlabs"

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
        openai_voice = channel.openai_voice or self.config.openai.default_voice
        kokoro_voice = channel.kokoro_voice

        # Run narration, music, and SFX production concurrently
        narration_segments, music_path, sfx_paths = await asyncio.gather(
            self._produce_narration(
                script, dirs, voice_id, openai_voice, kokoro_voice=kokoro_voice
            ),
            self._produce_music(script, dirs, channel),
            self._produce_sfx(script, dirs, channel),
        )

        # Concatenate narration segments into a single file
        narration_path = dirs["audio"] / "narration.mp3"
        await self._concatenate_audio_files(narration_segments, narration_path)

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

        # Subtitles are timed from the measured audio: script estimates drift
        # by minutes over a long video.
        srt_content = self._generate_srt(script.script_segments, segment_durations)
        subtitle_path = dirs["audio"] / "subtitles.srt"
        subtitle_path.write_text(srt_content, encoding="utf-8")
        logger.info("Subtitles saved to %s", subtitle_path)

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
        self, script: VideoScript, dirs: Dict[str, Path],
        voice_id: str, openai_voice: str = "alloy",
        kokoro_voice: Optional[str] = None,
    ) -> List[Path]:
        """Generate TTS audio for each script segment.

        Args:
            script: The video script.
            dirs: Must include "audio_segments" key.
            voice_id: ElevenLabs voice ID for TTS (used when OpenAI is not configured).
            openai_voice: OpenAI voice name (used when OpenAI is configured).
            kokoro_voice: Kokoro voice name (used when provider is kokoro);
                falls back to ``config.kokoro.default_voice``.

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

            if self._provider == "kokoro":
                audio_bytes = await self._tts_kokoro(
                    segment.narration_text,
                    kokoro_voice or self.config.kokoro.default_voice,
                )
            elif self._use_openai:
                audio_bytes = await self._tts_openai(
                    segment.narration_text, openai_voice
                )
            else:
                audio_bytes = await self._tts_segment(
                    segment.narration_text, voice_id
                )
            segment_path.write_bytes(audio_bytes)
            segment_paths.append(segment_path)

            # Record TTS cost (chars × rate) to the studio ledger
            char_count = len(segment.narration_text)
            if self._provider == "kokoro":
                # Local model: no per-char fee. Still logged so the ledger
                # shows volume alongside the paid providers.
                rate = 0.0
                provider = "kokoro"
            elif self._use_openai:
                rate = (
                    _OPENAI_TTS_HD_USD_PER_CHAR
                    if "hd" in self.config.openai.model.lower()
                    else _OPENAI_TTS_SD_USD_PER_CHAR
                )
                provider = "openai"
            else:
                rate = _ELEVENLABS_USD_PER_CHAR
                provider = "elevenlabs"
            record_cost(
                self.video_id,
                stage="audio_production",
                provider=provider,
                units=float(char_count),
                unit_type="chars",
                cost_usd=char_count * rate,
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
        async def _do_call() -> bytes:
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

        return await asyncio.wait_for(_do_call(), timeout=self._tts_outer_timeout)

    async def _tts_openai(self, text: str, voice: str) -> bytes:
        """Convert text to speech using OpenAI TTS API.

        Handles texts longer than the API character limit by splitting
        at sentence boundaries and concatenating the resulting audio.

        Args:
            text: The narration text to convert.
            voice: OpenAI voice name (alloy, echo, fable, onyx, nova, shimmer, sage).

        Returns:
            Raw audio bytes (MP3).
        """
        max_chars = self.config.openai.max_chunk_chars
        if len(text) <= max_chars:
            return await self._tts_openai_single(text, voice)

        # Split into chunks at sentence boundaries
        chunks = self._split_text_into_chunks(text, max_chars)
        logger.info(
            "Text exceeds %d chars (%d chars total), split into %d chunks",
            max_chars, len(text), len(chunks),
        )

        audio_parts: List[bytes] = []
        for i, chunk in enumerate(chunks):
            logger.debug("OpenAI TTS chunk %d/%d (%d chars)", i + 1, len(chunks), len(chunk))
            part = await self._tts_openai_single(chunk, voice)
            audio_parts.append(part)

        return b"".join(audio_parts)

    async def _tts_openai_single(self, text: str, voice: str) -> bytes:
        """Make a single OpenAI TTS API call.

        Args:
            text: Text to convert (should be <= max_chunk_chars).
            voice: OpenAI voice name.

        Returns:
            Raw MP3 audio bytes.
        """
        assert self.openai_client is not None

        async def _do_call() -> bytes:
            response = await self.openai_client.audio.speech.create(
                model=self.config.openai.model,
                voice=voice,
                input=text,
                response_format="mp3",
            )
            return response.read()

        return await asyncio.wait_for(_do_call(), timeout=self._tts_outer_timeout)

    async def _tts_kokoro(self, text: str, voice: str) -> bytes:
        """Synthesize ``text`` locally with Kokoro and return MP3 bytes.

        Synthesis is CPU-bound, so it runs in a worker thread to keep the
        event loop (and the studio heartbeat) responsive.
        """
        import numpy as np

        cfg = self.config.kokoro
        if self._kokoro is None:
            from kokoro_onnx import Kokoro  # heavy import; only when used
            self._kokoro = await asyncio.to_thread(
                Kokoro, str(cfg.model_path), str(cfg.voices_path)
            )

        chunks = self._split_text_into_chunks(text, cfg.max_chunk_chars) or [text]
        parts = []
        sample_rate = 24000
        for chunk in chunks:
            samples, sample_rate = await asyncio.to_thread(
                self._kokoro.create, chunk, voice=voice, speed=cfg.voice_speeds.get(voice, cfg.speed), lang=cfg.lang,
                sentence_pause=cfg.sentence_pause, clause_pause=cfg.clause_pause,
            )
            parts.append(samples)
        audio = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
        pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return await self._encode_pcm_to_mp3(pcm, sample_rate)

    async def _encode_pcm_to_mp3(self, pcm: bytes, sample_rate: int) -> bytes:
        """Encode mono s16le PCM to 128k MP3 (same format as the API providers)."""
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-hide_banner", "-loglevel", "error",
            "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
            "-ar", "44100", "-codec:a", "libmp3lame", "-b:a", "128k",
            "-f", "mp3", "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate(pcm)
        if proc.returncode != 0 or not out:
            raise RuntimeError(
                f"ffmpeg MP3 encode failed: {err.decode(errors='replace')[:500]}"
            )
        return out

    async def preflight(self) -> None:
        """Verify the configured TTS provider can actually accept work.

        Runs a tiny call (~1 character) before any expensive upstream stage
        (script generation, video clip generation, etc.) so quota / scope /
        auth failures abort the run for ~$0.0001 instead of $1-3 in
        already-paid-for Anthropic + FAL spend.
        """
        if self._provider == "kokoro":
            cfg = self.config.kokoro
            for label, path in (("model", cfg.model_path), ("voices", cfg.voices_path)):
                if not Path(path).is_file():
                    raise RuntimeError(
                        f"Kokoro {label} file not found at {path}. "
                        "Download it from the kokoro-onnx model-files-v1.0 release."
                    )
        elif self._use_openai:
            assert self.openai_client is not None
            try:
                await self.openai_client.audio.speech.create(
                    model=self.config.openai.model,
                    voice=self.config.openai.default_voice,
                    input=".",
                    response_format="mp3",
                )
            except Exception as exc:
                raise RuntimeError(
                    f"OpenAI TTS preflight failed: {exc}. "
                    "Top up your account or switch provider before running."
                ) from exc
        else:
            # Cheapest validation we can do for ElevenLabs without spending
            # quota: ensure the API key is non-empty. A real test would burn
            # ElevenLabs credits.
            if not self.config.elevenlabs.api_key:
                raise RuntimeError(
                    "ElevenLabs API key is empty and OpenAI TTS not configured."
                )

    @staticmethod
    def _split_text_into_chunks(text: str, max_chars: int) -> List[str]:
        """Split text into chunks at sentence boundaries, each <= max_chars.

        Splits on sentence-ending punctuation (.!?) followed by whitespace.
        If a single sentence exceeds max_chars, it is included as-is.

        Args:
            text: Full narration text.
            max_chars: Maximum characters per chunk.

        Returns:
            List of text chunks.
        """
        sentences = re.split(r'(?<=[.!?])\s+', text)

        chunks: List[str] = []
        current_chunk = ""

        for sentence in sentences:
            candidate = f"{current_chunk} {sentence}".strip() if current_chunk else sentence
            if len(candidate) <= max_chars:
                current_chunk = candidate
            else:
                if current_chunk:
                    chunks.append(current_chunk)
                current_chunk = sentence

        if current_chunk:
            chunks.append(current_chunk)

        return chunks

    async def _produce_music(
        self,
        script: VideoScript,
        dirs: Dict[str, Path],
        channel: ChannelConfig,
    ) -> Path:
        """Produce background music: local file first, ElevenLabs as fallback.

        Priority:
        1. Random file from assets/music/{channel.name}/
        2. ElevenLabs music generation (existing behavior)

        Args:
            script: The video script (used for duration calculation).
            dirs: Must include "audio" key.
            channel: Channel config.

        Returns:
            Path to the music MP3 file (looped/trimmed to match narration).
        """
        music_path = dirs["audio"] / "music.mp3"

        # Resume support: skip if music already generated
        if music_path.exists() and music_path.stat().st_size > 0:
            logger.info("Music already exists, skipping generation (%d bytes)", music_path.stat().st_size)
            return music_path

        # Calculate target duration from script
        total_seconds = sum(
            seg.duration_estimate_seconds for seg in script.script_segments
        )

        # Try local music first
        local_music = await self._load_local_music(channel.name, total_seconds, music_path)
        if local_music is not None:
            return local_music

        # Fallback: ElevenLabs music generation
        return await self._produce_music_elevenlabs(dirs, channel, total_seconds)

    async def _load_local_music(
        self, channel_name: str, target_duration: float, output_path: Path
    ) -> Optional[Path]:
        """Pick a random local music file and loop/trim it to target duration.

        Looks in {config.music.local_music_dir}/{channel_name}/ for audio files.

        Args:
            channel_name: Channel name (subdirectory name).
            target_duration: Desired music duration in seconds.
            output_path: Where to write the final looped/trimmed music file.

        Returns:
            Path to the output file if successful, None if no local music available.
        """
        music_dir = self.config.music.local_music_dir / channel_name
        if not music_dir.is_dir():
            logger.info("No local music directory: %s", music_dir)
            return None

        # Collect all supported audio files
        supported = self.config.music.supported_formats
        candidates: List[Path] = []
        for ext in supported:
            candidates.extend(music_dir.glob(f"*.{ext}"))

        if not candidates:
            logger.info("No music files found in %s", music_dir)
            return None

        # Pick a random track
        chosen = random.choice(candidates)
        logger.info("Selected local music: %s", chosen.name)

        # Probe the duration of the chosen file
        try:
            source_duration = await self._probe_audio_duration(chosen)
        except RuntimeError as exc:
            logger.warning("Could not probe local music file %s: %s", chosen, exc)
            return None

        # Loop/trim to match target duration using ffmpeg
        await self._loop_trim_audio(chosen, output_path, source_duration, target_duration)

        logger.info(
            "Local music prepared: %s -> %s (%.1fs)",
            chosen.name, output_path, target_duration,
        )
        return output_path

    async def _loop_trim_audio(
        self, source: Path, output: Path, source_duration: float, target_duration: float
    ) -> None:
        """Loop (if shorter) or trim (if longer) an audio file to a target duration.

        Uses ffmpeg's -stream_loop for looping and -t for trimming.
        Adds a short fade-out at the end to avoid abrupt cuts.

        Args:
            source: Path to the source audio file.
            output: Path for the output file.
            source_duration: Duration of the source file in seconds.
            target_duration: Desired output duration in seconds.
        """
        fade_duration = min(3.0, target_duration * 0.05)
        fade_start = target_duration - fade_duration

        if source_duration >= target_duration:
            cmd = [
                "ffmpeg", "-y",
                "-i", str(source),
                "-t", str(target_duration),
                "-af", f"afade=t=out:st={fade_start}:d={fade_duration}",
                "-c:a", "libmp3lame", "-q:a", "2",
                str(output),
            ]
        else:
            loops_needed = int(target_duration / source_duration) + 1
            cmd = [
                "ffmpeg", "-y",
                "-stream_loop", str(loops_needed),
                "-i", str(source),
                "-t", str(target_duration),
                "-af", f"afade=t=out:st={fade_start}:d={fade_duration}",
                "-c:a", "libmp3lame", "-q:a", "2",
                str(output),
            ]

        logger.info(
            "Looping/trimming music: %.1fs source -> %.1fs target",
            source_duration, target_duration,
        )

        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()

        if process.returncode != 0:
            raise RuntimeError(
                f"ffmpeg loop/trim failed (rc={process.returncode}): {stderr.decode()}"
            )

    async def _produce_music_elevenlabs(
        self,
        dirs: Dict[str, Path],
        channel: ChannelConfig,
        total_seconds: float,
    ) -> Path:
        """Generate background music using ElevenLabs Music API (fallback).

        Args:
            dirs: Must include "audio" key.
            channel: Channel config (used for music_style).
            total_seconds: Target duration in seconds.

        Returns:
            Path to the generated music MP3 file.
        """
        music_path = dirs["audio"] / "music.mp3"
        music_length_ms = min(int(total_seconds * 1000), 300_000)

        prompt = f"{channel.music_style} background music for a YouTube video"

        logger.info(
            "Generating music via ElevenLabs: style=%s, duration=%dms",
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

    _MAX_CUE_CHARS = 120

    def _generate_srt(
        self,
        segments: List[ScriptSegment],
        durations: Optional[List[float]] = None,
    ) -> str:
        """Build an SRT subtitle file, one short cue per sentence.

        Each segment is placed using its measured audio length from
        ``durations`` (falling back to the script's estimate), then its text is
        split into sentence-sized cues of at most ``_MAX_CUE_CHARS``. A cue's
        share of the segment's time is proportional to its character count,
        which tracks TTS speaking time closely enough for captions.
        """
        blocks: List[str] = []
        current_time = 0.0
        entry = 0

        for i, segment in enumerate(segments):
            seg_len = (
                durations[i]
                if durations is not None and i < len(durations)
                else segment.duration_estimate_seconds
            )
            seg_end = current_time + seg_len
            cues = self._split_into_cues(segment.narration_text)
            total_chars = sum(len(c) for c in cues) or 1
            elapsed_chars = 0
            for j, cue in enumerate(cues):
                start = current_time + seg_len * elapsed_chars / total_chars
                elapsed_chars += len(cue)
                end = seg_end if j == len(cues) - 1 else (
                    current_time + seg_len * elapsed_chars / total_chars
                )
                entry += 1
                blocks.append(
                    f"{entry}\n{self._format_srt_timestamp(start)} --> "
                    f"{self._format_srt_timestamp(end)}\n{cue}"
                )
            current_time = seg_end

        return "\n\n".join(blocks) + "\n"

    @classmethod
    def _split_into_cues(cls, text: str) -> List[str]:
        """Split narration into sentences, wrapping any over the cue limit."""
        sentences = [s for s in re.split(r"(?<=[.!?…])\s+", text.strip()) if s]
        cues: List[str] = []
        for sentence in sentences:
            line = ""
            for word in sentence.split():
                if line and len(line) + 1 + len(word) > cls._MAX_CUE_CHARS:
                    cues.append(line)
                    line = word
                else:
                    line = f"{line} {word}" if line else word
            if line:
                cues.append(line)
        return cues or [text]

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
