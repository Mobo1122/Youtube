import pytest
from src.config import (
    PipelineConfig,
    AnthropicConfig,
    ElevenLabsConfig,
    OpenAIConfig,
    FalConfig,
    ChannelConfig,
)


@pytest.fixture(autouse=True)
def _auto_approve_pipeline_gates(monkeypatch):
    """Auto-approve pipeline gates in all tests by default.

    Gate tests explicitly override this by re-patching
    `src.pipeline._wait_for_gate_decision` inside their `with patch(...)` block.
    """
    try:
        import src.pipeline as _pipeline

        monkeypatch.setattr(
            _pipeline, "_wait_for_gate_decision", lambda *a, **kw: "approve"
        )
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _stub_audio_preflight(monkeypatch):
    """Skip the TTS preflight in tests — they don't have real API keys."""
    try:
        import src.audio_producer as _ap

        async def _noop(self):
            return None

        monkeypatch.setattr(_ap.AudioProducer, "preflight", _noop)
    except Exception:
        pass


@pytest.fixture
def base_config():
    return PipelineConfig(
        anthropic=AnthropicConfig(api_key="test-anthropic-key"),
        elevenlabs=ElevenLabsConfig(api_key="test-elevenlabs-key"),
        fal=FalConfig(api_key="test-fal-key"),
    )


@pytest.fixture
def sample_channel():
    return ChannelConfig(
        name="test_channel",
        niche="technology explainers",
        target_audience="tech enthusiasts 18-35",
        tone="informative but casual",
        video_length_minutes=8,
        voice_id="JBFqnCBsd6RMkjVDRZzb",
        openai_voice="alloy",
        music_style="ambient electronic",
    )


@pytest.fixture
def openai_config():
    return PipelineConfig(
        anthropic=AnthropicConfig(api_key="test-anthropic-key"),
        elevenlabs=ElevenLabsConfig(api_key="test-elevenlabs-key"),
        openai=OpenAIConfig(api_key="test-openai-key"),
        fal=FalConfig(api_key="test-fal-key"),
    )


@pytest.fixture
def sample_script_dict():
    return {
        "title": "Why CPUs Need Cache Memory",
        "description": "An exploration of CPU caches and why they matter.",
        "tags": ["cpu", "cache", "technology"],
        "script_segments": [
            {
                "segment_index": 0,
                "narration_text": "Have you ever wondered why your computer feels slow?",
                "visual_description": "Animated CPU chip zooming in to reveal internal cache layers glowing blue",
                "duration_estimate_seconds": 10.0,
                "sfx_description": "digital whoosh",
            },
            {
                "segment_index": 1,
                "narration_text": "The answer lies in a tiny piece of memory called cache.",
                "visual_description": "Side-by-side comparison of RAM stick and CPU cache, with speed indicators",
                "duration_estimate_seconds": 12.0,
                "sfx_description": None,
            },
        ],
        "thumbnail_concept": "Glowing CPU chip with visible cache layers, text 'THE SECRET INSIDE'",
        "estimated_total_duration": 22.0,
    }
