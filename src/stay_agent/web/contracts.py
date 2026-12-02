from __future__ import annotations

from typing import Any, Callable, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ..product.models import CardHotel, TripBrief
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


class DecisionCardRead(BaseModel):
    """Stored card shape for responses.

    ``brief`` stays a plain object: the request-time date-window rule in
    ``TripBrief`` must not run when reading a historical card.
    """

    card_id: str
    share_id: str
    brief: dict[str, Any]
    hotels: list[CardHotel]
    why_not: list[dict[str, str]] = Field(default_factory=list)
    context: dict[str, dict[str, Any]] = Field(default_factory=dict)
    recommendation: dict[str, Any] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    disclaimer: str
    generated_at: str
    model: str
    cost_cny: float = 0.0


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
    live_available: bool = False
    replay_dates: dict[str, str] | None = None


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
    card: DecisionCardRead | None = None
    share_id: str | None = None
    error: str | None = None
    next_action: str | None = None
    created_at: str
    updated_at: str


class ShareResponse(BaseModel):
    card: DecisionCardRead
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


class UsageProvider(BaseModel):
    provider: str
    used: int
    budget: int | None = None
    cost_cny: float = 0.0
    budget_cny: float | None = None


class UsageDaily(BaseModel):
    used: int
    cap: int


class UsageCache(BaseModel):
    entries: int
    fresh: int
    stale: int


class UsageResponse(BaseModel):
    period: str
    providers: list[UsageProvider]
    daily: dict[str, UsageDaily]
    cache: UsageCache
    synced_at: str | None = None
    # True when the quota/cache database exists but could not be read
    # (corrupt, locked, missing schema, or unreadable parent): the remaining
    # fields are then an empty snapshot rather than a 500.
    degraded: bool = False
