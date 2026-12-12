from __future__ import annotations

from enum import Enum
from pathlib import Path
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field


class ScriptSegment(BaseModel):
    """A single segment of the video script."""

    segment_index: int
    segment_type: Literal["hook", "content", "cta"] = "content"
    narration_text: str
    visual_description: str
    duration_estimate_seconds: float = Field(ge=3.0, le=600.0)
    sfx_description: Optional[str] = None


class ChapterSpec(BaseModel):
    """A YouTube chapter — title shown in the description timeline.

    Long-form scripts emit one ChapterSpec per outline act; short-form
    scripts may leave VideoScript.chapters empty and let the description
    builder fall back to per-segment chapters.
    """

    title: str
    start_segment_index: int


class VideoScript(BaseModel):
    """Complete script output from the script generator."""

    title: str
    description: str
    tags: List[str]
    script_segments: List[ScriptSegment]
    thumbnail_concept: str
    thumbnail_text: str = ""
    estimated_total_duration: float
    chapters: Optional[List[ChapterSpec]] = None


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
    segment_durations: List[float] = []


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


class RedditStory(BaseModel):
    """A sourced Reddit post for narration."""

    subreddit: str
    post_id: str
    title: str
    author: str
    selftext: str
    score: int
    url: str
    created_utc: float
    word_count: int


class CostEntry(BaseModel):
    """A single API cost record."""

    api_name: str
    operation: str
    cost_usd: float
    timestamp: str
