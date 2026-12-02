from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import ValidationError

from ..config import Settings
from ..product.cache import ProviderCache
from ..product.cities import CITIES
from ..product.models import PARTIES, PREFERENCES, TripBrief
from ..product.quota import QuotaDecision, QuotaLedger
from ..product.service import snapshot_as_of
from .contracts import (
    TERMINAL_STATUSES,
    ConfigResponse,
    ErrorResponse,
    HealthResponse,
    JobResponse,
    ResearchAccepted,
    SSEEvent,
    ShareResponse,
    UsageCache,
    UsageDaily,
    UsageProvider,
    UsageResponse,
)
from .jobs import TERMINAL_EVENT_TYPES, JobRunner
from .settings import cors_origins, web_settings
from .store import JobRecord, JobStore

logger = logging.getLogger(__name__)

_EMPTY_CACHE_STATS = {"entries": 0, "fresh": 0, "stale": 0}

FALLBACK_BRIEF = {
    "city": "上海",
    "checkin": "2026-12-05",
    "checkout": "2026-12-07",
    "budget_per_night": 800,
    "party": "带老人",
    "preferences": ["安静", "含早", "近地铁"],
    "origin": "虹桥机场",
    "notes": "",
}


def _defaults(settings: Settings) -> dict[str, Any]:
    payload = dict(FALLBACK_BRIEF)
    try:
        configured = json.loads(
            settings.web_default_brief.read_text(encoding="utf-8")
        )
        if isinstance(configured, dict):
            payload.update(configured)
    except (OSError, ValueError):
        pass
    if settings.data_source == "live":
        today = date.today()
        payload["checkin"] = (today + timedelta(days=10)).isoformat()
        payload["checkout"] = (today + timedelta(days=12)).isoformat()
    return payload


def _replay_dates(settings: Settings) -> dict[str, str] | None:
    try:
        payload = json.loads(settings.web_default_brief.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    checkin = payload.get("checkin")
    checkout = payload.get("checkout")
    if not isinstance(checkin, str) or not isinstance(checkout, str):
        return None
    return {"checkin": checkin, "checkout": checkout}


def _validate_brief(payload: Any, settings: Settings) -> TripBrief:
    context = None
    if settings.data_source == "replay":
        pinned = snapshot_as_of(settings)
        if pinned is not None:
            context = {"today": pinned}
    try:
        return TripBrief.model_validate(payload, context=context)
    except Exception as exc:  # noqa: BLE001 - surface as a structured 400
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_brief",
                "message": str(exc),
                "next_action": "检查城市、日期与预算后重试",
            },
        ) from exc


def _empty_usage_stats(settings: Settings) -> dict[str, Any]:
    """Usage shape with zero counters, derived from configured budgets."""
    budgets = {
        "serpapi": int(settings.serpapi_monthly_budget),
        "bocha": int(settings.bocha_monthly_budget),
    }
    cost_budgets = {"deepseek": float(settings.deepseek_monthly_budget_cny)}
    return {
        "period": datetime.now(timezone.utc).strftime("%Y-%m"),
        "providers": [
            {
                "provider": name,
                "used": 0,
                "budget": budgets.get(name),
                "cost_cny": 0.0,
                "budget_cny": cost_budgets.get(name),
            }
            for name in sorted(set(budgets) | set(cost_budgets))
        ],
        "daily": {
            "research": {"used": 0, "cap": int(settings.research_daily_cap)}
        },
        "synced_at": None,
    }


def _usage_snapshot(
    settings: Settings,
) -> tuple[dict[str, Any], dict[str, int], bool]:
    """Read usage/cache stats without creating or 500ing on the database.

    Returns ``(stats, cache_stats, degraded)``. A missing database is simply
    empty usage and is never created here. If the path cannot be checked or
    read (corrupt, locked, or its parent directory is unreadable), the
    snapshot degrades to empty zeros with ``degraded=True`` instead of raising
    ``sqlite3.Error`` or ``OSError``.
    """
    path = settings.cache_db_path
    try:
        if not path.exists():
            return _empty_usage_stats(settings), dict(_EMPTY_CACHE_STATS), False
        stats = QuotaLedger.from_settings(settings, readonly=True).stats()
        cache_stats = ProviderCache(path, readonly=True).stats(strict=True)
    except (sqlite3.Error, OSError) as exc:
        logger.warning("usage snapshot degraded: %s", type(exc).__name__)
        return _empty_usage_stats(settings), dict(_EMPTY_CACHE_STATS), True
    return stats, cache_stats, False


def _preflight_live(settings: Settings) -> None:
    if settings.data_source != "live":
        return
    missing: list[str] = []
    if not settings.serpapi_api_key:
        missing.append("STAY_SERPAPI_API_KEY")
    if not settings.fake_llm and not settings.deepseek_api_key:
        missing.append("STAY_DEEPSEEK_API_KEY")
    if missing:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "config",
                "message": "live 模式缺少：" + "、".join(missing),
                "next_action": "配置 .env 后重启，或使用 STAY_WEB_DATA_SOURCE=replay",
            },
        )
    try:
        ledger = QuotaLedger.from_settings(settings)
        decision = ledger.reserve_daily("research")
    except (sqlite3.Error, OSError) as exc:
        logger.warning(
            "live preflight quota storage unavailable: %s", type(exc).__name__
        )
        raise HTTPException(
            status_code=503,
            detail={
                "error": "quota_unavailable",
                "message": "配额存储暂不可用",
                "next_action": "检查 STAY_CACHE_DB_PATH 的数据库文件，或切换到演示快照模式",
            },
        ) from exc
    if decision != QuotaDecision.ALLOW:
        raise HTTPException(
            status_code=429,
            detail={
                "error": "quota_exhausted",
                "message": "今日真实研究次数已用完",
                "next_action": "明天再试，或切换到演示快照模式",
            },
        )


def _job_payload(record: JobRecord) -> JobResponse:
    return JobResponse(
        job_id=record.id,
        status=record.status,
        source=record.source,
        snapshot=record.snapshot,
        steps=record.steps,
        card=record.card,
        share_id=record.share_id,
        error=record.error,
        next_action=record.next_action,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def _sse_complete(record: JobRecord) -> bool:
    if record.status not in TERMINAL_STATUSES or not record.events:
        return False
    return record.events[-1].get("type") in TERMINAL_EVENT_TYPES


def create_app(
    *,
    settings: Settings | None = None,
    store: JobStore | None = None,
    runner: JobRunner | None = None,
    seed_example: bool = True,
) -> FastAPI:
    web = web_settings(settings)
    store = store or JobStore(web.web_database_path)
    runner = runner or JobRunner(store, web)

    example_share_id = None
    if seed_example:
        try:
            payload = json.loads(web.web_example_card.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = None
        if isinstance(payload, dict):
            try:
                example_share_id = store.seed_example(payload)
            except Exception:  # noqa: BLE001 - the demo must still boot
                example_share_id = None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        runner.shutdown()

    app = FastAPI(title="stay-agent web", version="0.1.0", lifespan=lifespan)
    app.state.settings = web
    app.state.store = store
    app.state.runner = runner
    app.state.example_share_id = example_share_id

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins(web),
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(HTTPException)
    async def _http_error(_request: Request, exc: HTTPException) -> JSONResponse:
        detail = exc.detail
        content = (
            detail
            if isinstance(detail, dict)
            else {"error": "http_error", "message": str(detail)}
        )
        return JSONResponse(
            status_code=exc.status_code, content=content, headers=exc.headers
        )

    @app.exception_handler(RequestValidationError)
    async def _request_error(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=400,
            content={
                "error": "invalid_request",
                "message": str(exc),
                "next_action": "检查请求体 JSON 后重试",
            },
        )

    @app.get("/api/config", response_model=ConfigResponse)
    def config(request: Request) -> ConfigResponse:
        state = request.app.state
        current: Settings = state.settings
        live_available = bool(
            current.serpapi_api_key
            and (current.web_fake_llm is True or current.deepseek_api_key)
        )
        return ConfigResponse(
            mode=current.data_source,
            snapshot=current.snapshot_id,
            model=current.model,
            cities=list(CITIES),
            parties=list(PARTIES),
            preferences=list(PREFERENCES),
            defaults=_defaults(current),
            example_share_id=state.example_share_id,
            live_available=live_available,
            replay_dates=_replay_dates(current),
        )

    @app.get("/api/health", response_model=HealthResponse)
    def health(request: Request) -> HealthResponse:
        current: Settings = request.app.state.settings
        return HealthResponse(
            mode=current.data_source,
            snapshot=current.snapshot_id,
            model=current.model,
        )

    @app.get("/api/usage", response_model=UsageResponse)
    def usage(request: Request) -> UsageResponse:
        """Usage dashboard data; ``degraded`` flags an unreadable database."""
        current: Settings = request.app.state.settings
        stats, cache_stats, degraded = _usage_snapshot(current)
        return UsageResponse(
            period=stats["period"],
            providers=[UsageProvider(**item) for item in stats["providers"]],
            daily={
                name: UsageDaily(**value) for name, value in stats["daily"].items()
            },
            cache=UsageCache(**cache_stats),
            synced_at=stats["synced_at"],
            degraded=degraded,
        )

    @app.post(
        "/api/trips/research",
        status_code=202,
        response_model=ResearchAccepted,
        responses={
            400: {"model": ErrorResponse},
            429: {"model": ErrorResponse},
            503: {"model": ErrorResponse},
        },
    )
    def start_research(
        payload: dict[str, Any],
        request: Request,
        response: Response,
        source: str | None = Query(default=None, description="replay | live"),
    ) -> ResearchAccepted:
        state = request.app.state
        current: Settings = state.settings
        job_settings = web_settings(current)
        if source is not None:
            if source not in ("replay", "live"):
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "invalid_source",
                        "message": "source 只能是 replay 或 live",
                        "next_action": "重新选择数据模式",
                    },
                )
            if source == "live":
                job_settings.data_source = "live"
                job_settings.snapshot_id = None
                job_settings.fake_llm = (
                    current.web_fake_llm
                    if current.web_fake_llm is not None
                    else False
                )
            else:
                job_settings.data_source = "replay"
                job_settings.snapshot_id = current.web_snapshot
                job_settings.fake_llm = True
        trip = _validate_brief(payload, job_settings)
        _preflight_live(job_settings)
        job_id = state.runner.submit(
            trip,
            source=job_settings.data_source,
            snapshot=job_settings.snapshot_id,
            settings=job_settings,
        )
        response.headers["Location"] = f"/api/trips/{job_id}"
        return ResearchAccepted(job_id=job_id)

    @app.get(
        "/api/trips/{job_id}",
        response_model=JobResponse,
        responses={404: {"model": ErrorResponse}},
    )
    def get_job(job_id: str, request: Request) -> JobResponse:
        record = request.app.state.store.get(job_id)
        if record is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "not_found",
                    "message": "job 不存在",
                    "next_action": "返回首页重新提交行程简报",
                },
            )
        return _job_payload(record)

    @app.get("/api/trips/{job_id}/stream")
    async def stream_job(
        job_id: str,
        request: Request,
        last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    ) -> Response:
        store: JobStore = request.app.state.store
        record = store.get(job_id)
        if record is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "not_found",
                    "message": "job 不存在",
                    "next_action": "返回首页重新提交行程简报",
                },
            )
        start = 0
        if last_event_id is not None:
            try:
                start = max(0, int(last_event_id) + 1)
            except ValueError:
                start = 0
        if (
            last_event_id is not None
            and record.status in TERMINAL_STATUSES
            and start >= len(record.events)
        ):
            # EventSource treats 204 as "stop reconnecting".
            return Response(status_code=204)

        async def generate():
            sent = start
            last_ping = time.monotonic()
            terminal_since: float | None = None
            yield "retry: 2000\n\n"
            while True:
                record = store.get(job_id)
                if record is None:
                    return
                pending = record.events[sent:]
                for offset, event in enumerate(pending):
                    event_id = sent + offset
                    try:
                        data = SSEEvent.model_validate(event).model_dump(
                            exclude_none=True
                        )
                    except ValidationError:
                        data = event
                    yield (
                        f"id: {event_id}\n"
                        f"event: {event.get('type', 'message')}\n"
                        f"data: {json.dumps(data, ensure_ascii=False)}\n\n"
                    )
                sent += len(pending)
                if _sse_complete(record):
                    return
                if record.status in TERMINAL_STATUSES:
                    terminal_since = terminal_since or time.monotonic()
                    if time.monotonic() - terminal_since > 5:
                        return
                else:
                    terminal_since = None
                if await request.is_disconnected():
                    return
                if time.monotonic() - last_ping > 15:
                    yield ": ping\n\n"
                    last_ping = time.monotonic()
                await asyncio.sleep(0.4)

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.get(
        "/api/share/{share_id}",
        response_model=ShareResponse,
        responses={404: {"model": ErrorResponse}},
    )
    def share(share_id: str, request: Request) -> ShareResponse:
        record = request.app.state.store.find_by_share(share_id)
        if record is None or record.card is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "not_found",
                    "message": "分享卡不存在",
                    "next_action": "返回首页重新发起研究",
                },
            )
        card = record.card
        return ShareResponse(
            card=card,
            status=record.status,
            generated_at=card.get("generated_at"),
            model=card.get("model"),
            cost_cny=card.get("cost_cny"),
        )

    return app
