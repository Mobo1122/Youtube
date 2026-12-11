"""Kokoro (local, free) TTS provider for AudioProducer."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest

from src.audio_producer import AudioProducer
from src.config import (
    AnthropicConfig,
    ChannelConfig,
    FalConfig,
    KokoroConfig,
    OpenAIConfig,
    PipelineConfig,
)
from src.models import ScriptSegment, VideoScript


@pytest.fixture(autouse=True)
def _stub_audio_preflight():
    """Override conftest's autouse no-op: the Kokoro preflight is a local file
    check (no API keys), so these tests exercise the real one."""
    yield


@pytest.fixture
def kokoro_config(tmp_path):
    model = tmp_path / "kokoro.onnx"
    voices = tmp_path / "voices.bin"
    model.write_bytes(b"x")
    voices.write_bytes(b"x")
    return PipelineConfig(
        anthropic=AnthropicConfig(api_key="test-anthropic-key"),
        # An OpenAI key is present on purpose: an explicit provider must win
        # over the legacy "OpenAI key set => use OpenAI" auto-selection.
        openai=OpenAIConfig(api_key="test-openai-key"),
        fal=FalConfig(api_key="test-fal-key"),
        tts_provider="kokoro",
        kokoro=KokoroConfig(model_path=model, voices_path=voices),
    )


def _script() -> VideoScript:
    segs = [
        {"segment_index": i, "narration_text": f"Sentence number {i}.",
         "visual_description": "v", "duration_estimate_seconds": 3.0}
        for i in range(2)
    ]
    return VideoScript(
        title="t", description="d", tags=[], thumbnail_concept="c",
        script_segments=[ScriptSegment(**s) for s in segs],
        estimated_total_duration=6.0,
    )


def _dirs(tmp_path: Path) -> dict:
    dirs = {"audio": tmp_path / "audio",
            "audio_segments": tmp_path / "audio" / "segs"}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


class FakeKokoro:
    """Stands in for kokoro_onnx.Kokoro: 0.5s of a 220Hz tone per call."""

    def __init__(self):
        self.calls = []

    def create(self, text, voice, speed=1.0, lang="en-us",
               sentence_pause=0.25, clause_pause=0.1):
        self.calls.append({"text": text, "voice": voice, "speed": speed, "lang": lang,
                           "sentence_pause": sentence_pause,
                           "clause_pause": clause_pause})
        sr = 24000
        t = np.arange(sr // 2) / sr
        return (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr


def test_channel_accepts_kokoro_voice():
    ch = ChannelConfig(name="c", kokoro_voice="bm_george")
    assert ch.kokoro_voice == "bm_george"


def test_default_provider_is_auto_so_existing_setups_are_unchanged(openai_config):
    assert openai_config.tts_provider == "auto"
    assert AudioProducer(openai_config)._provider == "openai"


def test_explicit_kokoro_provider_wins_over_openai_key(kokoro_config):
    ap = AudioProducer(kokoro_config)
    assert ap._provider == "kokoro"
    assert ap._use_openai is False


async def test_narration_uses_channel_kokoro_voice_and_records_zero_cost(
    kokoro_config, tmp_path
):
    ap = AudioProducer(kokoro_config, video_id="vid1")
    with patch.object(ap, "_tts_kokoro", new_callable=AsyncMock,
                      return_value=b"\xff\xfb" + b"\x00" * 10) as tts, \
         patch("src.audio_producer.record_cost") as rec:
        paths = await ap._produce_narration(
            _script(), _dirs(tmp_path), "el-voice", "alloy", kokoro_voice="bm_lewis"
        )
    assert len(paths) == 2
    assert all(c.args[1] == "bm_lewis" for c in tts.call_args_list)
    kw = rec.call_args.kwargs
    assert kw["provider"] == "kokoro"
    assert kw["cost_usd"] == 0.0
    assert kw["units"] > 0


async def test_narration_falls_back_to_default_kokoro_voice(kokoro_config, tmp_path):
    ap = AudioProducer(kokoro_config)
    with patch.object(ap, "_tts_kokoro", new_callable=AsyncMock,
                      return_value=b"\xff\xfb") as tts, \
         patch("src.audio_producer.record_cost"):
        await ap._produce_narration(_script(), _dirs(tmp_path), "el", "alloy")
    assert tts.call_args.args[1] == kokoro_config.kokoro.default_voice


async def test_tts_kokoro_returns_real_mp3_and_passes_speed_and_lang(kokoro_config):
    kokoro_config.kokoro.speed = 0.9
    kokoro_config.kokoro.lang = "en-gb"
    ap = AudioProducer(kokoro_config)
    fake = FakeKokoro()
    ap._kokoro = fake

    audio = await ap._tts_kokoro("Hello there. Sleep well.", "bm_george")

    # ffmpeg-encoded MP3: ID3 tag or an MPEG frame sync
    assert audio[:3] == b"ID3" or audio[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
    assert fake.calls[0]["voice"] == "bm_george"
    assert fake.calls[0]["speed"] == 0.9
    assert fake.calls[0]["lang"] == "en-gb"


async def test_tts_kokoro_passes_pause_lengths(kokoro_config):
    kokoro_config.kokoro.sentence_pause = 0.8
    kokoro_config.kokoro.clause_pause = 0.25
    ap = AudioProducer(kokoro_config)
    fake = FakeKokoro()
    ap._kokoro = fake

    await ap._tts_kokoro("Rest now. Breathe slowly.", "bm_george")

    assert fake.calls[0]["sentence_pause"] == 0.8
    assert fake.calls[0]["clause_pause"] == 0.25


async def test_voice_speed_override_keeps_voices_at_one_pace(kokoro_config):
    # Voices speak at different natural rates; a per-voice speed brings each
    # to the chosen pace, others use the shared speed.
    kokoro_config.kokoro.speed = 0.8
    kokoro_config.kokoro.voice_speeds = {"bm_fable": 0.66}
    ap = AudioProducer(kokoro_config)
    fake = FakeKokoro()
    ap._kokoro = fake

    await ap._tts_kokoro("Rest now.", "bm_fable")
    await ap._tts_kokoro("Rest now.", "bm_george")

    assert fake.calls[0]["speed"] == 0.66
    assert fake.calls[1]["speed"] == 0.8


async def test_tts_kokoro_chunks_long_text(kokoro_config):
    kokoro_config.kokoro.max_chunk_chars = 40
    ap = AudioProducer(kokoro_config)
    fake = FakeKokoro()
    ap._kokoro = fake
    text = "First calm sentence here. Second calm sentence here. Third one too."

    await ap._tts_kokoro(text, "bm_george")

    assert len(fake.calls) == 3
    assert all(len(c["text"]) <= 40 for c in fake.calls)


async def test_preflight_fails_when_model_file_missing(kokoro_config):
    kokoro_config.kokoro.model_path.unlink()
    ap = AudioProducer(kokoro_config)
    with pytest.raises(RuntimeError, match="Kokoro model"):
        await ap.preflight()


async def test_preflight_passes_with_model_files_present(kokoro_config):
    await AudioProducer(kokoro_config).preflight()
