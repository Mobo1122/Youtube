from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from src.models import PipelineState

logger = logging.getLogger(__name__)


def generate_video_id() -> str:
    """Generate a unique video ID based on timestamp + short UUID."""
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    short_id = uuid.uuid4().hex[:6]
    return f"{ts}_{short_id}"


def setup_logging(log_level: str = "INFO", log_file: Path | None = None) -> None:
    """Configure structured JSON logging."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file))

    logging.basicConfig(
        level=getattr(logging, log_level.upper()),
        format='{"time":"%(asctime)s","level":"%(levelname)s","module":"%(module)s","message":"%(message)s"}',
        handlers=handlers,
    )


def ensure_output_dirs(base_dir: Path, channel_name: str, video_id: str) -> dict[str, Path]:
    """Create and return the output directory structure for a video."""
    root = base_dir / channel_name / video_id
    dirs = {
        "root": root,
        "audio": root / "audio",
        "audio_segments": root / "audio" / "narration_segments",
        "audio_sfx": root / "audio" / "sfx",
        "video": root / "video",
        "video_clips": root / "video" / "clips",
        "thumbnails": root / "thumbnails",
    }
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


def save_pipeline_state(state: PipelineState, output_dir: Path) -> None:
    """Save pipeline state to metadata.json for resume capability."""
    state_path = output_dir / "metadata.json"
    state_path.write_text(state.model_dump_json(indent=2))


def load_pipeline_state(output_dir: Path) -> PipelineState | None:
    """Load pipeline state from metadata.json if it exists."""
    state_path = output_dir / "metadata.json"
    if not state_path.exists():
        return None
    return PipelineState.model_validate_json(state_path.read_text())


def track_cost(state: PipelineState, api_name: str, operation: str, cost_usd: float) -> None:
    """Record an API cost and update total."""
    state.total_cost_usd += cost_usd
    logger.info(f"Cost: {api_name}/{operation} = ${cost_usd:.4f} (total: ${state.total_cost_usd:.4f})")


class RateLimiter:
    """Simple token-bucket rate limiter."""

    def __init__(self, calls_per_minute: int):
        self.interval = 60.0 / calls_per_minute
        self.last_call = 0.0

    async def acquire(self) -> None:
        now = time.monotonic()
        elapsed = now - self.last_call
        if elapsed < self.interval:
            await asyncio.sleep(self.interval - elapsed)
        self.last_call = time.monotonic()
