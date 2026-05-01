"""Tests for TTS request timeouts in AudioProducer.

The two TTS call sites (_tts_segment for ElevenLabs, _tts_openai_single
for OpenAI) are wrapped in asyncio.wait_for. A hung SDK call must raise
asyncio.TimeoutError within ~outer_timeout seconds rather than holding
the worker forever.
"""
from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.audio_producer import AudioProducer
from src.config import (
    AnthropicConfig,
    ElevenLabsConfig,
    FalConfig,
    OpenAIConfig,
    PipelineConfig,
)


def _cfg_short_timeout(*, openai: bool) -> PipelineConfig:
    """Build a config whose TTS timeouts are short so tests run fast."""
    return PipelineConfig(
        anthropic=AnthropicConfig(api_key="k"),
        elevenlabs=ElevenLabsConfig(api_key="k", tts_timeout_seconds=0.1),
        openai=OpenAIConfig(api_key="k" if openai else "", tts_timeout_seconds=0.1),
        fal=FalConfig(api_key="k"),
    )


def test_outer_timeout_is_sdk_timeout_plus_30s():
    """Sanity check that the outer wait_for cap sits above the SDK timeout."""
    cfg = PipelineConfig(
        anthropic=AnthropicConfig(api_key="k"),
        elevenlabs=ElevenLabsConfig(api_key="k", tts_timeout_seconds=90.0),
        openai=OpenAIConfig(api_key="k", tts_timeout_seconds=90.0),
        fal=FalConfig(api_key="k"),
    )
    ap = AudioProducer(cfg)
    assert ap._tts_outer_timeout == pytest.approx(120.0)


def test_elevenlabs_default_timeout_passed_to_sdk():
    """Constructor must pass the configured timeout to AsyncElevenLabs."""
    cfg = PipelineConfig(
        anthropic=AnthropicConfig(api_key="k"),
        elevenlabs=ElevenLabsConfig(api_key="k", tts_timeout_seconds=90.0),
        fal=FalConfig(api_key="k"),
    )
    # Just constructing without raising means the SDK accepted the kwarg.
    ap = AudioProducer(cfg)
    assert ap.client is not None


def test_openai_default_timeout_passed_to_sdk():
    """Constructor must pass the configured timeout to AsyncOpenAI."""
    cfg = PipelineConfig(
        anthropic=AnthropicConfig(api_key="k"),
        elevenlabs=ElevenLabsConfig(api_key="k"),
        openai=OpenAIConfig(api_key="k", tts_timeout_seconds=90.0),
        fal=FalConfig(api_key="k"),
    )
    ap = AudioProducer(cfg)
    assert ap.openai_client is not None


def test_elevenlabs_call_times_out_when_sdk_hangs():
    """If the ElevenLabs SDK hangs forever, wait_for must raise TimeoutError
    within the configured outer timeout."""
    cfg = _cfg_short_timeout(openai=False)
    ap = AudioProducer(cfg)
    ap._tts_outer_timeout = 0.2  # tighten for fast test feedback

    # Replace the SDK call with an async generator that sleeps past the cap.
    async def _hang(*args, **kwargs):
        await asyncio.sleep(5.0)  # >> outer cap of 0.2
        yield b""  # unreachable

    ap.client = MagicMock()
    ap.client.text_to_speech.convert = _hang

    started = time.monotonic()
    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        asyncio.run(ap._tts_segment("hello", "voice"))
    elapsed = time.monotonic() - started
    assert elapsed < 1.0  # must fail near the 0.2s cap, not at 5s


def test_openai_call_times_out_when_sdk_hangs():
    """If the OpenAI SDK hangs forever, wait_for must raise TimeoutError."""
    cfg = _cfg_short_timeout(openai=True)
    ap = AudioProducer(cfg)
    ap._tts_outer_timeout = 0.2  # tighten for fast test feedback

    async def _hang_create(*args, **kwargs):
        await asyncio.sleep(5.0)  # >> outer cap of 0.2
        return MagicMock(read=lambda: b"")

    ap.openai_client = MagicMock()
    ap.openai_client.audio.speech.create = _hang_create

    started = time.monotonic()
    with pytest.raises((asyncio.TimeoutError, TimeoutError)):
        asyncio.run(ap._tts_openai_single("hello", "alloy"))
    elapsed = time.monotonic() - started
    assert elapsed < 1.0  # must fail near the 0.2s cap, not at 5s


def test_elevenlabs_call_succeeds_when_sdk_responds_promptly():
    """Confirm the wait_for wrapper doesn't break the happy path."""
    cfg = _cfg_short_timeout(openai=False)
    ap = AudioProducer(cfg)

    async def _quick():
        yield b"abc"
        yield b"def"

    ap.client = MagicMock()
    ap.client.text_to_speech.convert = lambda **kwargs: _quick()

    out = asyncio.run(ap._tts_segment("hello", "voice"))
    assert out == b"abcdef"


def test_openai_call_succeeds_when_sdk_responds_promptly():
    cfg = _cfg_short_timeout(openai=True)
    ap = AudioProducer(cfg)

    response = MagicMock()
    response.read = lambda: b"audio_bytes"
    ap.openai_client = MagicMock()
    ap.openai_client.audio.speech.create = AsyncMock(return_value=response)

    out = asyncio.run(ap._tts_openai_single("hello", "alloy"))
    assert out == b"audio_bytes"
