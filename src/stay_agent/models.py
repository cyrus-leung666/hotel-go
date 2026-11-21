from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Hotel(BaseModel):
    id: str
    name: str
    district: str
    brand: str
    rating: float
    address: str


class RoomType(BaseModel):
    hotel_id: str
    name: str
    base_price: float
    breakfast: bool
    cancelable: bool


class HotelOffer(BaseModel):
    hotel_id: str
    hotel_name: str
    district: str
    brand: str
    rating: float
    room_type: str
    price: float
    breakfast: bool
    cancelable: bool
    checkin: str
    checkout: str


class PricePoint(BaseModel):
    date: str
    price: float
    available: bool


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    tool_call_id: str
    name: str
    ok: bool
    content: Any = None
    error: str | None = None


class TraceEvent(BaseModel):
    ts: str
    request_id: str
    step: int
    event: str
    data: dict[str, Any] = Field(default_factory=dict)


class Scenario(BaseModel):
    id: str
    category: str
    user: str
    expected: dict[str, Any] = Field(default_factory=dict)
    script: list[dict[str, Any]] = Field(default_factory=list)
    hidden: bool = False


class AssertionResult(BaseModel):
    name: str
    passed: bool
    detail: str = ""


class AgentResult(BaseModel):
    request_id: str
    answer: str
    steps: int
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_results: list[ToolResult] = Field(default_factory=list)
    latency_s: float = 0.0
    cost_cny: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    trace_path: str = ""
    error: str | None = None


class ScenarioResult(BaseModel):
    scenario_id: str
    category: str
    repeat: int
    passed: bool
    assertions: list[AssertionResult] = Field(default_factory=list)
    answer: str = ""
    steps: int = 0
    latency_s: float = 0.0
    cost_cny: float = 0.0
    trace_path: str = ""
    error: str | None = None
    forbidden_calls: int = 0
    infra_error: bool = False
    infra_kind: str | None = None


class CategoryStats(BaseModel):
    total: int
    passed: int
    pass_rate: float


class EvalReport(BaseModel):
    model: str
    suite: str
    repeats: int
    scenarios: int
    pass_at_1: float
    pass_at_1_ci: tuple[float, float]
    pass_at_1_valid: float = 0.0
    pass_at_1_valid_ci: tuple[float, float] = (0.0, 0.0)
    pass_at_k: float
    total_cost_cny: float
    p50_latency_s: float
    p95_latency_s: float
    by_category: dict[str, CategoryStats]
    by_scenario: dict[str, CategoryStats] = Field(default_factory=dict)
    forbidden_tool_calls: int = 0
    infra_failures: int = 0
    valid_tasks: int = 0
    failures: list[dict[str, Any]] = Field(default_factory=list)


class GateCheck(BaseModel):
    name: str
    passed: bool
    detail: str = ""


class GateResult(BaseModel):
    passed: bool
    checks: list[GateCheck] = Field(default_factory=list)
    regressions: list[str] = Field(default_factory=list)
    new_failures: list[dict[str, Any]] = Field(default_factory=list)
    new_scenarios: list[str] = Field(default_factory=list)
    cost_per_task_cny: float = 0.0
    infra_failures: int = 0
    baseline_model: str = ""
    current_model: str = ""
    baseline_pass_at_1: float = 0.0
    current_pass_at_1: float = 0.0
