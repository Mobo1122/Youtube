from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class ScriptSegment(BaseModel):
    """A single segment of the video script."""

    segment_index: int
    narration_text: str
    visual_description: str
    duration_estimate_seconds: float = Field(ge=3.0, le=60.0)
    sfx_description: Optional[str] = None


class VideoScript(BaseModel):
    """Complete script output from the script generator."""

    title: str
    description: str
    tags: List[str]
    script_segments: List[ScriptSegment]
    thumbnail_concept: str
    estimated_total_duration: float


class TopicIdea(BaseModel):
    """A ranked topic suggestion."""

    rank: int
    topic: str
    hook: str
    estimated_views_potential: str  # "low", "medium", "high"


class AudioAssets(BaseModel):
    """Paths to all produced audio files."""

    narration_path: Path
    narration_segment_paths: List[Path]
    music_path: Path
    sfx_paths: List[Path]
    subtitle_path: Path
    total_duration_seconds: float


class VideoClip(BaseModel):
    """A single generated video clip."""

    segment_index: int
    clip_path: Path
    duration_seconds: float
    is_fallback: bool = False
    cost_usd: float = 0.0


class VideoAssets(BaseModel):
    """Paths to assembled video files."""

    assembled_path: Path
    shorts_path: Optional[Path] = None
    total_duration_seconds: float


class ThumbnailVariant(BaseModel):
    """A single thumbnail variant."""

    variant_index: int
    path: Path


class UploadResult(BaseModel):
    """Result of a YouTube upload."""

    video_id: str
    url: str
    status: str  # "private", "public", "unlisted", "scheduled"


class StageStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class PipelineState(BaseModel):
    """Tracks which stages have completed for resume capability."""

    video_id: str
    channel_name: str
    topic: str = ""
    stages: Dict[str, StageStatus] = {}
    script: Optional[VideoScript] = None
    audio: Optional[AudioAssets] = None
    video_clips: List[VideoClip] = []
    video_assets: Optional[VideoAssets] = None
    thumbnails: List[ThumbnailVariant] = []
    upload_result: Optional[UploadResult] = None
    total_cost_usd: float = 0.0


class CostEntry(BaseModel):
    """A single API cost record."""

    api_name: str
    operation: str
    cost_usd: float
    timestamp: str
