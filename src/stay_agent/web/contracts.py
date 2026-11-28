from __future__ import annotations

from typing import Any, Callable, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ..product.models import DecisionCard, TripBrief
from ..product.pipeline import ResearchOutcome

JobStatus = Literal["queued", "researching", "ready", "partial", "failed"]
TERMINAL_STATUSES = frozenset({"ready", "partial", "failed"})

SSEEventType = Literal[
    "research_started",
    "step_started",
    "step_finished",
    "card_ready",
    "research_failed",
]


class ResearchServiceLike(Protocol):
    """The seam between the web job runner and the research pipeline."""

    def research(
        self,
        brief: TripBrief,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ResearchOutcome: ...


class ErrorResponse(BaseModel):
    error: str
    message: str
    next_action: str | None = None


class ConfigResponse(BaseModel):
    mode: Literal["replay", "live"]
    snapshot: str | None
    model: str
    cities: list[str]
    parties: list[str]
    preferences: list[str]
    defaults: dict[str, Any]
    example_share_id: str | None = None


class ResearchAccepted(BaseModel):
    job_id: str
    status: Literal["queued"] = "queued"


class StepPayload(BaseModel):
    step: str
    status: str
    latency_ms: int = 0
    error: str = ""
    retryable: bool = False
    next_action: str | None = None


class JobResponse(BaseModel):
    job_id: str
    status: JobStatus
    source: str
    snapshot: str | None = None
    steps: list[StepPayload] = Field(default_factory=list)
    card: DecisionCard | None = None
    share_id: str | None = None
    error: str | None = None
    next_action: str | None = None
    created_at: str
    updated_at: str


class ShareResponse(BaseModel):
    card: DecisionCard
    status: JobStatus
    generated_at: str | None = None
    model: str | None = None
    cost_cny: float | None = None


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    mode: Literal["replay", "live"]
    snapshot: str | None
    model: str


class SSEEvent(BaseModel):
    """One server-sent event payload; unknown fields stay forward-compatible."""

    model_config = ConfigDict(extra="allow")

    type: SSEEventType
    step: str | None = None
    status: str | None = None
    latency_ms: int | None = None
    error: str | None = None
    reason: str | None = None
    retryable: bool | None = None
    next_action: str | None = None
    card_id: str | None = None
    share_id: str | None = None
    city: str | None = None
    brief: dict[str, Any] | None = None
