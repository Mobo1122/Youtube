from __future__ import annotations

import os
import logging
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel
import yaml

logger = logging.getLogger(__name__)


class AnthropicConfig(BaseModel):
    api_key: str = ""
    model: str = "claude-sonnet-5-5"
    max_tokens: int = 16384


class ElevenLabsConfig(BaseModel):
    api_key: str = ""
    default_voice_id: str = "JBFqnCBsd6RMkjVDRZzb"
    model: str = "eleven_multilingual_v2"
    music_model: str = "music_v1"
    output_format: str = "mp3_44100_128"
    # Per-request HTTP timeout. A hung TTS socket used to hold the worker
    # for hours; with this set, individual requests fail fast and the
    # studio's existing soft-retry/backoff path takes over.
    tts_timeout_seconds: float = 90.0


class OpenAIConfig(BaseModel):
    api_key: str = ""
    model: str = "tts-1-hd"
    default_voice: str = "alloy"
    max_chunk_chars: int = 4096
    # Per-request HTTP timeout — see ElevenLabsConfig.tts_timeout_seconds.
    tts_timeout_seconds: float = 90.0


class KokoroConfig(BaseModel):
    """Local Kokoro-82M TTS via kokoro-onnx (Apache-2.0, runs on CPU, free).

    Model files come from the kokoro-onnx ``model-files-v1.0`` release; the
    Dockerfile downloads them to these default paths.
    """
    model_path: Path = Path("/opt/kokoro/kokoro-v1.0.int8.onnx")
    voices_path: Path = Path("/opt/kokoro/voices-v1.0.bin")
    default_voice: str = "bm_george"
    # Sleep pacing. Measured with bm_george on real script text:
    # speed 0.9 / default pauses = ~196 wpm; 0.8 / 0.8s / 0.25s = ~168 wpm.
    speed: float = 0.8
    sentence_pause: float = 0.8
    clause_pause: float = 0.25
    # Each voice has its own natural rate (bm_fable ran 182 wpm where
    # bm_george ran 151 at the same speed), so a voice listed here gets its
    # own speed to land at narration_wpm; others use ``speed``.
    voice_speeds: Dict[str, float] = {}
    lang: str = "en-gb"
    # Kokoro batches internally, but smaller chunks keep memory flat and make
    # a single bad sentence cheap to retry.
    max_chunk_chars: int = 1000


class MusicConfig(BaseModel):
    local_music_dir: Path = Path("assets/music")
    supported_formats: List[str] = ["mp3", "wav", "flac", "ogg", "m4a"]


class FalConfig(BaseModel):
    api_key: str = ""
    image_model: str = "fal-ai/flux/schnell"
    max_retries: int = 3


class YouTubeConfig(BaseModel):
    client_secrets_path: str = "client_secret.json"
    token_path: str = "token.json"
    default_privacy: str = "private"
    default_category_id: str = "22"


class FFmpegConfig(BaseModel):
    crossfade_duration: float = 0.5
    music_volume_db: float = -20.0
    subtitle_font_size: int = 24
    output_resolution: str = "1920x1080"
    shorts_resolution: str = "1080x1920"
    video_codec: str = "libx264"
    audio_codec: str = "aac"


class UploadSchedule(BaseModel):
    days: List[str] = []
    time: str = "14:00"
    timezone: str = "US/Eastern"
    privacy: str = "private"


class ChannelConfig(BaseModel):
    name: str
    # Human-readable name shown in the dashboard, Slack alerts, and video
    # descriptions. The YAML ``name`` stays as the stable internal id used
    # for filenames, tokens, and DB rows. Falls back to a title-cased
    # version of ``name`` if not set.
    display_name: str = ""
    niche: str = ""
    target_audience: str = ""
    tone: str = "informative"
    video_length_minutes: int = 8
    voice_id: Optional[str] = None
    openai_voice: Optional[str] = None
    kokoro_voice: Optional[str] = None
    music_style: str = "ambient"
    thumbnail_style: str = ""
    upload_schedule: UploadSchedule = UploadSchedule()
    sfx_enabled: bool = True
    shorts_enabled: bool = True
    youtube_channel_id: Optional[str] = None
    thumbnail_templates: List[str] = []
    reddit_sourcing: Optional[dict] = None
    # Set to False to pause this channel — planner won't add new entries
    # and the worker won't pick existing ones for production.
    enabled: bool = True


class StudioConfig(BaseModel):
    slack_webhook_url: str = ""
    quality_min_score: float = 0.7
    quality_max_attempts: int = 3
    planning_horizon_days: int = 10
    check_interval_hours: int = 4
    daily_cost_alert_usd: float = 50.0
    # Hard daily cost ceiling. The worker stops starting new videos once the
    # day's recorded spend (from the costs ledger) crosses this. Sits above
    # the alert: alert fires first via Slack; if spend keeps climbing, this
    # is the actual brake. Pre-revenue safety net, not a normal-day budget.
    daily_cost_hard_limit_usd: float = 100.0
    archive_after_days: int = 30


class PipelineConfig(BaseModel):
    anthropic: AnthropicConfig = AnthropicConfig()
    elevenlabs: ElevenLabsConfig = ElevenLabsConfig()
    openai: OpenAIConfig = OpenAIConfig()
    kokoro: KokoroConfig = KokoroConfig()
    # "auto" keeps the legacy rule (OpenAI if a key is set, else ElevenLabs);
    # "kokoro" | "openai" | "elevenlabs" pins the narration provider.
    tts_provider: Literal["auto", "kokoro", "openai", "elevenlabs"] = "auto"
    # Words per minute the narrator actually reads at. Long-form scripts are
    # sized from this, so it must match the TTS settings: measured 151 wpm for
    # Kokoro bm_george at the defaults above over ~1,900 words of real script
    # (11 Dec 2026). Too high a value gives over-long videos, too low short ones.
    narration_wpm: int = 150
    music: MusicConfig = MusicConfig()
    fal: FalConfig = FalConfig()
    youtube: YouTubeConfig = YouTubeConfig()
    ffmpeg: FFmpegConfig = FFmpegConfig()
    studio: StudioConfig = StudioConfig()
    output_dir: Path = Path("./output")
    log_level: str = "INFO"


def load_config(config_path: Path) -> PipelineConfig:
    """Load pipeline config from YAML, with env var overrides."""
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(config_path) as f:
        raw = yaml.safe_load(f) or {}

    config = PipelineConfig(**raw)

    # Environment variable overrides
    env_overrides = {
        "ANTHROPIC_API_KEY": ("anthropic", "api_key"),
        "ELEVENLABS_API_KEY": ("elevenlabs", "api_key"),
        "OPENAI_API_KEY": ("openai", "api_key"),
        "FAL_KEY": ("fal", "api_key"),
        "SLACK_WEBHOOK_URL": ("studio", "slack_webhook_url"),
    }
    for env_var, (section, key) in env_overrides.items():
        value = os.environ.get(env_var)
        if value:
            setattr(getattr(config, section), key, value)

    return config


def load_channel_config(channel_path: Path) -> ChannelConfig:
    """Load a channel-specific configuration."""
    if not channel_path.exists():
        raise FileNotFoundError(f"Channel config not found: {channel_path}")

    with open(channel_path) as f:
        raw = yaml.safe_load(f) or {}

    return ChannelConfig(**raw)
