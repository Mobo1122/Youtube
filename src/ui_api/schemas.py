"""Response schemas for UI API. Pydantic v2 BaseModels."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel


class RunSummary(BaseModel):
    video_id: str
    channel: str
    topic: str
    status: str
    created_at: int
    finished_at: Optional[int] = None
    failed_stage: Optional[str] = None
    failure_reason: Optional[str] = None
    gate_blocked_on: Optional[str] = None
    total_cost_usd: float
    youtube_video_id: Optional[str] = None


class StageInfo(BaseModel):
    name: str
    status: str
    started_at: Optional[int] = None
    finished_at: Optional[int] = None
    progress: float
    message: Optional[str] = None


class CostLine(BaseModel):
    provider: str
    stage: str
    cost_usd: float
    occurred_at: int


class RunDetail(RunSummary):
    stages: list[StageInfo]
    costs: list[CostLine]
    artifacts: list[str]


class MonthRollup(BaseModel):
    month: str
    runs_completed: int
    total_cost_usd: float
    videos_published: int


class AwaitingGate(BaseModel):
    video_id: str
    gate: str
    topic: str


class ChannelCard(BaseModel):
    name: str
    display_name: str
    current_run: Optional[RunSummary] = None
    awaiting_gate: Optional[AwaitingGate] = None


class Dashboard(BaseModel):
    month_rollup: MonthRollup
    channels: list[ChannelCard]


class ChannelInfo(BaseModel):
    name: str
    display_name: str
    video_length_minutes: Optional[int] = None


class TriggerRunRequest(BaseModel):
    channel: str
    topic: str


class ActionAccepted(BaseModel):
    """Response for any POST action endpoint."""
    action_id: int
    status: str = "accepted"


class GateDecisionRequest(BaseModel):
    decision: Literal["approve", "reject", "regenerate"]
    notes: Optional[str] = None


class CostSummaryRow(BaseModel):
    channel: str
    total_usd: float
    runs: int


class CostSummary(BaseModel):
    month: str
    rows: list[CostSummaryRow]
    total_usd: float
    by_provider: dict[str, float]


class CalendarEntryResp(BaseModel):
    channel: str
    scheduled_at: str
    topic: str
    status: Optional[str] = None


class VideoMetricsRow(BaseModel):
    youtube_video_id: str
    channel: str
    topic: str
    video_id: str
    total_views: int
    total_watch_time_min: float
    avg_ctr: Optional[float] = None
    days_tracked: int
