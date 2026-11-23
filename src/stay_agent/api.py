from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel

from .agent import Agent
from .config import Settings
from .db import connect, ensure_seeded
from .llm import DeepSeekClient, ScriptedLLM
from .sources import build_sources
from .tools import ToolRegistry

settings = Settings()
app = FastAPI(title="stay-agent", version="0.1.0")

_state: dict[str, Any] = {
    "requests": 0,
    "errors": 0,
    "total_cost_cny": 0.0,
    "latencies": deque(maxlen=500),
}
_rate: dict[str, deque[float]] = defaultdict(deque)


class ChatRequest(BaseModel):
    message: str


class ChatResponse(BaseModel):
    answer: str
    trace_id: str
    steps: int
    cost_cny: float
    error: str | None = None


def _demo_script() -> list[dict[str, Any]]:
    return [
        {
            "tool_call": "search_hotels",
            "arguments": {
                "district": "南山区",
                "checkin": "2026-12-20",
                "checkout": "2026-12-22",
                "max_price": 500,
                "min_rating": 4.5,
                "limit": 3,
            },
        },
        {
            "final": "（脚本演示）已查询深圳南山区 2026-12-20 至 2026-12-22、"
            "每晚 500 元以内、评分 4.5 以上的酒店。价格与来源见 trace。"
        },
    ]


def _check_rate(ip: str) -> None:
    now = time.time()
    window = _rate[ip]
    while window and now - window[0] > 86400:
        window.popleft()
    if len(window) >= settings.rate_limit_per_day:
        raise HTTPException(status_code=429, detail="daily rate limit exceeded")
    window.append(now)


def _run(message: str):
    ensure_seeded(settings)
    conn = connect(settings.database_path)
    try:
        tools = ToolRegistry(
            conn,
            settings.output_dir,
            sources=build_sources(settings),
        )
        if settings.fake_llm or not settings.deepseek_api_key:
            llm = ScriptedLLM(_demo_script())
        else:
            llm = DeepSeekClient(
                settings.deepseek_api_key,
                settings.deepseek_base_url,
                settings.model,
                settings.timeout_s,
            )
        agent = Agent(llm, tools, settings)
        return agent.run(message)
    finally:
        conn.close()


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "model": settings.model,
        "fake_llm": settings.fake_llm,
        "data_source": settings.data_source,
    }


@app.get("/ready")
def ready() -> dict[str, Any]:
    path = ensure_seeded(settings)
    conn = connect(path)
    try:
        count = conn.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()["n"]
    finally:
        conn.close()
    if count == 0:
        raise HTTPException(status_code=503, detail="database is not seeded")
    return {"status": "ready", "hotels": count, "db": str(path)}


@app.get("/metrics")
def metrics() -> dict[str, Any]:
    latencies = list(_state["latencies"])
    p95 = sorted(latencies)[max(0, int(0.95 * (len(latencies) - 1)))] if latencies else 0.0
    return {
        "requests": _state["requests"],
        "errors": _state["errors"],
        "total_cost_cny": round(_state["total_cost_cny"], 6),
        "p95_latency_s": round(p95, 3),
        "rate_limit_per_day": settings.rate_limit_per_day,
    }


@app.post("/chat", response_model=ChatResponse)
def chat(req: ChatRequest, request: Request) -> ChatResponse:
    ip = request.client.host if request.client else "unknown"
    _check_rate(ip)
    started = time.perf_counter()
    _state["requests"] += 1
    try:
        result = _run(req.message)
        _state["latencies"].append(time.perf_counter() - started)
        _state["total_cost_cny"] += result.cost_cny
        return ChatResponse(
            answer=result.answer,
            trace_id=result.request_id,
            steps=result.steps,
            cost_cny=result.cost_cny,
            error=result.error,
        )
    except Exception as exc:  # noqa: BLE001
        _state["errors"] += 1
        raise HTTPException(status_code=500, detail=str(exc)) from exc
