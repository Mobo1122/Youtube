from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.audio_producer import AudioProducer
from src.models import AudioAssets, ScriptSegment, VideoScript


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_script(segments: list[dict] | None = None) -> VideoScript:
    """Build a minimal VideoScript for testing."""
    if segments is None:
        segments = [
            {
                "segment_index": 0,
                "narration_text": "Hello, welcome to the video.",
                "visual_description": "Intro animation",
                "duration_estimate_seconds": 5.0,
                "sfx_description": "whoosh",
            },
            {
                "segment_index": 1,
                "narration_text": "Let us dive into the topic.",
                "visual_description": "Topic reveal",
                "duration_estimate_seconds": 8.0,
                "sfx_description": None,
            },
            {
                "segment_index": 2,
                "narration_text": "Thanks for watching, please subscribe.",
                "visual_description": "Outro card",
                "duration_estimate_seconds": 6.0,
                "sfx_description": "chime sound",
            },
        ]
    return VideoScript(
        title="Test Video",
        description="A test video",
        tags=["test"],
        script_segments=[ScriptSegment(**s) for s in segments],
        thumbnail_concept="test thumbnail",
        estimated_total_duration=sum(s["duration_estimate_seconds"] for s in segments),
    )


# ---------------------------------------------------------------------------
# Test: _format_srt_timestamp
# ---------------------------------------------------------------------------

class TestSrtTimestampFormat:
    """Verify that seconds are formatted as HH:MM:SS,mmm."""

    def test_zero(self, base_config):
        ap = AudioProducer(base_config)
        assert ap._format_srt_timestamp(0.0) == "00:00:00,000"

    def test_simple_seconds(self, base_config):
        ap = AudioProducer(base_config)
        assert ap._format_srt_timestamp(1.5) == "00:00:01,500"

    def test_minutes_and_seconds(self, base_config):
        ap = AudioProducer(base_config)
        assert ap._format_srt_timestamp(125.75) == "00:02:05,750"

    def test_hours(self, base_config):
        ap = AudioProducer(base_config)
        assert ap._format_srt_timestamp(3661.123) == "01:01:01,123"

    def test_large_milliseconds_rounding(self, base_config):
        ap = AudioProducer(base_config)
        # 0.9999 seconds -> should be 999 ms (truncated to int)
        result = ap._format_srt_timestamp(0.999)
        assert result == "00:00:00,999"


# ---------------------------------------------------------------------------
# Test: _generate_srt
# ---------------------------------------------------------------------------

class TestGenerateSrtContent:
    """Verify SRT output format with numbered entries and timestamps."""

    def test_generate_srt_content(self, base_config):
        ap = AudioProducer(base_config)
        script = _make_script()

        srt = ap._generate_srt(script.script_segments)

        # Should contain entry numbers 1, 2, 3
        assert "\n1\n" in srt or srt.startswith("1\n")
        assert "\n2\n" in srt
        assert "\n3\n" in srt

        # Should contain the narration text
        for seg in script.script_segments:
            assert seg.narration_text in srt

    def test_srt_timestamps_present(self, base_config):
        ap = AudioProducer(base_config)
        script = _make_script()

        srt = ap._generate_srt(script.script_segments)

        # First segment: 00:00:00,000 --> 00:00:05,000
        assert "00:00:00,000 --> 00:00:05,000" in srt
        # Second segment: 00:00:05,000 --> 00:00:13,000
        assert "00:00:05,000 --> 00:00:13,000" in srt
        # Third segment: 00:00:13,000 --> 00:00:19,000
        assert "00:00:13,000 --> 00:00:19,000" in srt

    def test_srt_blocks_separated_by_blank_line(self, base_config):
        ap = AudioProducer(base_config)
        script = _make_script()

        srt = ap._generate_srt(script.script_segments)
        blocks = srt.strip().split("\n\n")
        assert len(blocks) == 3


# ---------------------------------------------------------------------------
# Test: _produce_narration (mocked TTS + ffmpeg)
# ---------------------------------------------------------------------------

class TestProduceNarration:
    """Mock the TTS calls and ffmpeg concatenation, verify segment files."""

    async def test_produce_narration_creates_segments(
        self, base_config, sample_channel, tmp_path
    ):
        ap = AudioProducer(base_config)
        script = _make_script()

        dirs = {
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "narration_segments",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)

        fake_audio = b"\xff\xfb\x90\x00" + b"\x00" * 100  # fake MP3 bytes

        async def fake_tts(text, voice_id):
            return fake_audio

        with patch.object(ap, "_tts_segment", side_effect=fake_tts):
            segments = await ap._produce_narration(
                script, dirs, sample_channel.voice_id
            )

        # Should have produced one segment file per script segment
        assert len(segments) == 3
        for seg_path in segments:
            assert seg_path.exists()
            assert seg_path.suffix == ".mp3"

        # Each segment file should contain the fake audio bytes
        for seg_path in segments:
            assert seg_path.read_bytes() == fake_audio


# ---------------------------------------------------------------------------
# Test: _produce_music (mocked ElevenLabs client)
# ---------------------------------------------------------------------------

class TestProduceMusic:
    """Mock the ElevenLabs music API, verify output file is created."""

    async def test_produce_music_creates_file(
        self, base_config, sample_channel, tmp_path
    ):
        ap = AudioProducer(base_config)
        script = _make_script()

        dirs = {"audio": tmp_path / "audio"}
        dirs["audio"].mkdir(parents=True, exist_ok=True)

        fake_music_bytes = b"\xff\xfb\x90\x00" + b"\x00" * 200

        async def fake_music_iter(**kwargs):
            yield fake_music_bytes

        ap.client = MagicMock()
        ap.client.music = MagicMock()
        ap.client.music.compose = MagicMock(
            side_effect=lambda **kwargs: fake_music_iter(**kwargs)
        )

        music_path = await ap._produce_music(script, dirs, sample_channel)

        assert music_path.exists()
        assert music_path.suffix == ".mp3"
        assert music_path.read_bytes() == fake_music_bytes

        # Verify compose was called with expected parameters
        ap.client.music.compose.assert_called_once()
        call_kwargs = ap.client.music.compose.call_args[1]
        assert call_kwargs["force_instrumental"] is True
        assert call_kwargs["music_length_ms"] <= 300_000


# ---------------------------------------------------------------------------
# Test: _produce_sfx (mocked ElevenLabs client)
# ---------------------------------------------------------------------------

class TestProduceSfx:
    """Mock the ElevenLabs SFX API, verify output files and caching."""

    async def test_produce_sfx_creates_files(
        self, base_config, sample_channel, tmp_path
    ):
        ap = AudioProducer(base_config)
        script = _make_script()  # segments 0 and 2 have sfx_description

        dirs = {"audio_sfx": tmp_path / "audio" / "sfx"}
        dirs["audio_sfx"].mkdir(parents=True, exist_ok=True)

        fake_sfx_bytes = b"\xff\xfb\x90\x00" + b"\x00" * 50

        async def fake_sfx_iter(**kwargs):
            yield fake_sfx_bytes

        ap.client = MagicMock()
        ap.client.text_to_sound_effects = MagicMock()
        ap.client.text_to_sound_effects.convert = MagicMock(
            side_effect=lambda **kwargs: fake_sfx_iter(**kwargs)
        )

        sfx_paths = await ap._produce_sfx(script, dirs, sample_channel)

        # Segments 0 ("whoosh") and 2 ("chime sound") have SFX
        assert len(sfx_paths) == 2
        for sfx_path in sfx_paths:
            assert sfx_path.exists()
            assert sfx_path.suffix == ".mp3"

    async def test_produce_sfx_skips_when_disabled(
        self, base_config, sample_channel, tmp_path
    ):
        ap = AudioProducer(base_config)
        script = _make_script()

        dirs = {"audio_sfx": tmp_path / "audio" / "sfx"}
        dirs["audio_sfx"].mkdir(parents=True, exist_ok=True)

        sample_channel.sfx_enabled = False

        sfx_paths = await ap._produce_sfx(script, dirs, sample_channel)
        assert sfx_paths == []


# ---------------------------------------------------------------------------
# Test: full produce orchestration (everything mocked)
# ---------------------------------------------------------------------------

class TestProduceOrchestration:
    """Verify that produce() wires narration, music, SFX, and SRT together."""

    async def test_produce_returns_audio_assets(
        self, base_config, sample_channel, tmp_path
    ):
        ap = AudioProducer(base_config)
        script = _make_script()

        dirs = {
            "root": tmp_path,
            "audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "narration_segments",
            "audio_sfx": tmp_path / "audio" / "sfx",
        }
        for d in dirs.values():
            d.mkdir(parents=True, exist_ok=True)

        # Create fake segment files
        seg_paths = []
        for i in range(3):
            p = dirs["audio_segments"] / f"segment_{i:03d}.mp3"
            p.write_bytes(b"\x00" * 50)
            seg_paths.append(p)

        narration_path = dirs["audio"] / "narration.mp3"
        narration_path.write_bytes(b"\x00" * 150)

        music_path = dirs["audio"] / "music.mp3"
        music_path.write_bytes(b"\x00" * 200)

        sfx_paths = [
            dirs["audio_sfx"] / "sfx_000.mp3",
            dirs["audio_sfx"] / "sfx_002.mp3",
        ]
        for p in sfx_paths:
            p.write_bytes(b"\x00" * 50)

        with patch.object(
            ap, "_produce_narration", new_callable=AsyncMock, return_value=seg_paths
        ) as mock_narration, patch.object(
            ap, "_produce_music", new_callable=AsyncMock, return_value=music_path
        ) as mock_music, patch.object(
            ap, "_produce_sfx", new_callable=AsyncMock, return_value=sfx_paths
        ) as mock_sfx, patch.object(
            ap, "_concatenate_audio_files", new_callable=AsyncMock
        ) as mock_concat, patch.object(
            ap, "_probe_audio_duration", new_callable=AsyncMock, return_value=19.0
        ) as mock_probe:
            result = await ap.produce(script, dirs, sample_channel)

        assert isinstance(result, AudioAssets)
        assert result.narration_path == dirs["audio"] / "narration.mp3"
        assert len(result.narration_segment_paths) == 3
        assert result.music_path == music_path
        assert len(result.sfx_paths) == 2
        assert result.subtitle_path.suffix == ".srt"
        assert result.total_duration_seconds == 19.0

        mock_narration.assert_called_once()
        mock_music.assert_called_once()
        mock_sfx.assert_called_once()
        # Called once for total narration + once per segment for chapter durations
        assert mock_probe.call_count == 4  # 1 total + 3 segments
        mock_probe.assert_any_call(dirs["audio"] / "narration.mp3")
        assert result.segment_durations == [19.0, 19.0, 19.0]


# ---------------------------------------------------------------------------
# Test: _probe_audio_duration
# ---------------------------------------------------------------------------

class TestProbeAudioDuration:
    """Verify ffprobe integration for audio duration probing."""

    async def test_probe_returns_duration(self, base_config, tmp_path):
        ap = AudioProducer(base_config)
        audio_file = tmp_path / "narration.mp3"
        audio_file.write_bytes(b"\x00" * 100)

        mock_process = AsyncMock()
        mock_process.returncode = 0
        mock_process.communicate = AsyncMock(return_value=(b"524.4\n", b""))

        with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=mock_process):
            result = await ap._probe_audio_duration(audio_file)

        assert result == 524.4

    async def test_probe_raises_on_failure(self, base_config, tmp_path):
        ap = AudioProducer(base_config)
        audio_file = tmp_path / "narration.mp3"
        audio_file.write_bytes(b"\x00" * 100)

        mock_process = AsyncMock()
        mock_process.returncode = 1
        mock_process.communicate = AsyncMock(return_value=(b"", b"error"))

        with patch("asyncio.create_subprocess_exec", new_callable=AsyncMock, return_value=mock_process):
            with pytest.raises(RuntimeError, match="ffprobe failed"):
                await ap._probe_audio_duration(audio_file)
