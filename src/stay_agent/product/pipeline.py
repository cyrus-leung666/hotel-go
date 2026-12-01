from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Protocol

from ..llm import LLMClient
from ..sources.base import SnapshotMissing, SourceError
from .card import template_card
from .models import DecisionCard, HotelOffer, TripBrief, WebResult
from .pagefetch import PageText
from .scoring import rank_offers
from .synthesis import synthesize_card

logger = logging.getLogger(__name__)

StepStatus = Literal["ok", "failed", "skipped"]
ResearchStatus = Literal["ready", "partial", "failed"]

JOB_TIMEOUT_S = 120.0
STEP_TIMEOUTS = {
    "hotels": 25.0,
    "weather": 10.0,
    "traffic": 15.0,
    "events": 20.0,
    "web": 20.0,
    "page": 10.0,
    "synthesize": 60.0,
}


class HotelProvider(Protocol):
    def search(self, city: str, checkin: str, checkout: str) -> list[HotelOffer]: ...


class WeatherProvider(Protocol):
    def fetch(self, city: str, checkin: str, checkout: str) -> dict[str, Any]: ...


class TrafficProvider(Protocol):
    def route(self, city: str, origin: str | None = None) -> dict[str, Any]: ...


class EventProvider(Protocol):
    def search(self, city: str, start: str, end: str) -> dict[str, Any]: ...


class WebSearchProvider(Protocol):
    def search(self, query: str, *, count: int = 5) -> list[WebResult]: ...


class PageProvider(Protocol):
    def fetch(self, url: str) -> PageText: ...


@dataclass
class StepResult:
    step: str
    status: StepStatus  # ok | failed | skipped
    latency_ms: int = 0
    error: str = ""
    retryable: bool = False
    next_action: str | None = None


@dataclass
class ResearchOutcome:
    status: ResearchStatus  # ready | partial | failed
    card: DecisionCard | None
    steps: list[StepResult] = field(default_factory=list)
    error: str | None = None
    next_action: str | None = None


class _SynthesisFailed(RuntimeError):
    """The LLM returned no usable card (transport or validation failure)."""


_EMIT_LOCK = threading.RLock()
_NON_RETRYABLE_MARKERS = (
    "required",
    "not configured",
    "invalid api key",
    "invalid key",
    "unauthorized",
    "forbidden",
    "permission denied",
    "quota exhausted",
    "not valid json",
    "not a json",
    "unexpected",
    "request failed (4",
    "error 400",
    "error 401",
    "error 403",
    "error 404",
)


def _emit(
    on_event: Callable[[dict[str, Any]], None] | None,
    payload: dict[str, Any],
) -> None:
    """Deliver one event; a broken consumer must not fail the research job.

    Callbacks run synchronously under a re-entrant lock. They must be
    non-blocking; the future API layer should enqueue events rather than doing
    network I/O here.
    """
    if on_event is None:
        return
    try:
        with _EMIT_LOCK:
            on_event(payload)
    except Exception:  # noqa: BLE001 - SSE/UI failures are non-fatal
        logger.warning("on_event callback failed", exc_info=True)


def _step_payload(result: StepResult) -> dict[str, Any]:
    return {
        "type": "step_finished",
        "step": result.step,
        "status": result.status,
        "latency_ms": result.latency_ms,
        "error": result.error,
        "reason": result.error,
        "retryable": result.retryable,
        "next_action": result.next_action,
    }


def _emit_research_failed(
    on_event: Callable[[dict[str, Any]], None] | None,
    *,
    step: str,
    error: str,
    retryable: bool,
    next_action: str,
) -> None:
    _emit(on_event, {
        "type": "research_failed",
        "step": step,
        "error": error,
        "reason": error,
        "retryable": retryable,
        "next_action": next_action,
    })


def _is_retryable(exc: BaseException) -> bool:
    if not isinstance(exc, Exception):
        return False
    if isinstance(exc, (ValueError, TypeError, KeyError, SnapshotMissing)):
        return False
    if isinstance(exc, SourceError):
        declared = getattr(exc, "retryable", None)
        if isinstance(declared, bool):
            return declared
        message = str(exc).lower()
        return not any(marker in message for marker in _NON_RETRYABLE_MARKERS)
    return True


def _next_action(retryable: bool) -> str:
    if retryable:
        return "稍后重试该步骤或跳过"
    return "检查服务配置或输入后重试"


def _skipped(
    step: str,
    on_event: Callable[[dict[str, Any]], None] | None,
    reason: str = "job deadline exceeded",
) -> StepResult:
    result = StepResult(
        step=step,
        status="skipped",
        error=reason,
        retryable=True,
        next_action="本次已跳过，可稍后重新发起研究",
    )
    _emit(on_event, _step_payload(result))
    return result


def _call(
    step: str,
    fn: Callable[[], Any],
    timeout_s: float,
    on_event: Callable[[dict[str, Any]], None] | None,
) -> tuple[StepResult, Any]:
    """Run ``fn`` in a daemon thread, bounding how long we wait for it.

    Python cannot kill a running thread; a timed-out provider call may keep
    running until its own HTTP timeout. Daemon threads at least cannot block
    interpreter exit. Provider timeouts are kept inside the step budget when
    the service is wired.
    """
    started = time.perf_counter()
    _emit(on_event, {"type": "step_started", "step": step})
    box: dict[str, Any] = {}
    finished = threading.Event()

    def _target() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - hand back to caller
            box["error"] = exc
        finally:
            finished.set()

    worker = threading.Thread(target=_target, name=f"stay-agent-{step}", daemon=True)
    worker.start()
    timed_out = not finished.wait(max(0.0, timeout_s))
    if timed_out:
        value = None
        result = StepResult(
            step=step,
            status="failed",
            error=f"timeout after {timeout_s:g}s",
            retryable=True,
            next_action="稍后重试或跳过该步骤",
        )
    elif "error" in box:
        value = None
        exc = box["error"]
        retryable = _is_retryable(exc)
        result = StepResult(
            step=step,
            status="failed",
            error=str(exc) or exc.__class__.__name__,
            retryable=retryable,
            next_action=getattr(exc, "next_action", None)
            or _next_action(retryable),
        )
        logger.warning("step %s failed: %s", step, exc)
        logger.debug("step %s traceback", step, exc_info=exc)
    elif "value" not in box:
        value = None
        result = StepResult(
            step=step,
            status="failed",
            error="step aborted without a result",
            retryable=False,
            next_action="检查服务配置或输入后重试",
        )
        logger.warning("step %s aborted without a result", step)
    else:
        value = box.get("value")
        result = StepResult(step=step, status="ok")
    result.latency_ms = int((time.perf_counter() - started) * 1000)
    _emit(on_event, _step_payload(result))
    return result, value


def run_research(
    brief: TripBrief,
    *,
    hotels: HotelProvider,
    weather: WeatherProvider | None = None,
    traffic: TrafficProvider | None = None,
    events: EventProvider | None = None,
    websearch: WebSearchProvider | None = None,
    pagefetch: PageProvider | None = None,
    llm: LLMClient | None = None,
    model: str = "scripted",
    web_results_limit: int = 6,
    max_pages: int = 3,
    job_timeout_s: float = JOB_TIMEOUT_S,
    clock: Callable[[], float] = time.monotonic,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> ResearchOutcome:
    """Run the research pipeline, degrading instead of raising.

    Each step has a timeout and the whole job has a deadline (120s by
    default). Provider failures mark that step failed and the pipeline
    continues. ``ready`` means every step succeeded; ``partial`` means an
    optional step failed or was skipped; ``failed`` means hotel prices are
    unavailable, so no card is produced.
    """
    steps: list[StepResult] = []
    web_results_limit = max(1, web_results_limit)
    max_pages = max(0, max_pages)
    checkin = brief.checkin.isoformat()
    checkout = brief.checkout.isoformat()
    _emit(on_event, {
        "type": "research_started",
        "city": brief.city,
        "brief": brief.model_dump(mode="json"),
    })
    deadline = clock() + max(0.0, job_timeout_s)
    # Keep room for LLM synthesis: optional research must not starve the card.
    synth_reserve = STEP_TIMEOUTS["synthesize"] if llm is not None else 0.0
    optional_deadline = deadline - min(synth_reserve, max(0.0, job_timeout_s))

    def remaining() -> float:
        return max(0.0, deadline - clock())

    def remaining_optional() -> float:
        return max(0.0, optional_deadline - clock())

    hotel_step, offers = _call(
        "hotels",
        lambda: hotels.search(brief.city, checkin, checkout),
        min(STEP_TIMEOUTS["hotels"], remaining()),
        on_event,
    )
    steps.append(hotel_step)
    if hotel_step.status != "ok" or not offers:
        if hotel_step.status != "ok":
            error = f"酒店价格不可用：{hotel_step.error}"
            retryable = hotel_step.retryable
            next_action = hotel_step.next_action or _next_action(retryable)
        else:
            error = "酒店价格不可用：未找到候选酒店"
            retryable = False
            next_action = "放宽预算、调整日期或换城市后重试"
        outcome = ResearchOutcome(
            status="failed",
            card=None,
            steps=steps,
            error=error,
            next_action=next_action,
        )
        _emit_research_failed(
            on_event,
            step="hotels",
            error=error,
            retryable=retryable,
            next_action=next_action,
        )
        return outcome

    context: dict[str, dict[str, Any]] = {}
    tasks: dict[str, tuple[Callable[[], Any], float]] = {}
    if weather is not None:
        tasks["weather"] = (
            lambda: weather.fetch(brief.city, checkin, checkout),
            STEP_TIMEOUTS["weather"],
        )
    if traffic is not None:
        tasks["traffic"] = (
            lambda: traffic.route(brief.city, brief.origin),
            STEP_TIMEOUTS["traffic"],
        )
    if events is not None:
        tasks["events"] = (
            lambda: events.search(brief.city, checkin, checkout),
            STEP_TIMEOUTS["events"],
        )
    if tasks:
        budget = remaining_optional()
        runnable = {
            key: (fn, min(timeout_s, budget))
            for key, (fn, timeout_s) in tasks.items()
            if budget > 0
        }
        task_results: dict[str, tuple[StepResult, Any]] = {}
        if runnable:
            with ThreadPoolExecutor(max_workers=len(runnable)) as pool:
                futures = {
                    key: pool.submit(_call, key, fn, timeout_s, on_event)
                    for key, (fn, timeout_s) in runnable.items()
                }
                for key, future in futures.items():
                    task_results[key] = future.result()
        for key in tasks:
            if key in task_results:
                result, value = task_results[key]
                steps.append(result)
                if value is not None:
                    context[key] = value
            else:
                steps.append(_skipped(key, on_event))

    web_results: list[WebResult] = []
    if websearch is not None:
        month = brief.checkin.month
        if brief.party in {"带老人", "带娃"}:
            second_query = f"{brief.city} 带父母 住哪个区域 方便"
        else:
            second_query = f"{brief.city} 住哪个区域 方便"
        queries = [f"{brief.city} {month} 月 酒店 怎么选 避坑", second_query]
        seen_urls: set[str] = set()
        for index, query in enumerate(queries, start=1):
            budget = remaining_optional()
            if budget <= 0:
                steps.append(_skipped(f"web_{index}", on_event))
                continue
            result, results = _call(
                f"web_{index}",
                lambda q=query: websearch.search(q, count=web_results_limit),
                min(STEP_TIMEOUTS["web"], budget),
                on_event,
            )
            steps.append(result)
            for item in results or []:
                if item.url in seen_urls:
                    continue
                seen_urls.add(item.url)
                web_results.append(item)
        web_results = web_results[:web_results_limit]

    pages: list[PageText] = []
    if pagefetch is not None and llm is not None and web_results and max_pages > 0:
        # Try every candidate so anti-bot/JS pages don't leave the synthesis
        # prompt short; stop as soon as max_pages succeed.
        attempts = len(web_results)
        for index, web in enumerate(web_results[:attempts], start=1):
            if len(pages) >= max_pages:
                break
            budget = remaining_optional()
            if budget <= 0:
                steps.append(_skipped(f"page_{index}", on_event))
                continue
            result, page = _call(
                f"page_{index}",
                lambda url=web.url: pagefetch.fetch(url),
                min(STEP_TIMEOUTS["page"], budget),
                on_event,
            )
            steps.append(result)
            if page is not None:
                pages.append(page)

    try:
        ranked = rank_offers(offers, brief)
    except Exception as exc:  # noqa: BLE001 - degrade instead of raising
        logger.exception("ranking failed")
        retryable = _is_retryable(exc)
        error = f"候选排序失败：{exc}"
        rank_step = StepResult(
            step="rank",
            status="failed",
            error=error,
            retryable=retryable,
            next_action=_next_action(retryable),
        )
        steps.append(rank_step)
        _emit(on_event, _step_payload(rank_step))
        outcome = ResearchOutcome(
            status="failed",
            card=None,
            steps=steps,
            error=error,
            next_action=rank_step.next_action,
        )
        _emit_research_failed(
            on_event,
            step="rank",
            error=error,
            retryable=retryable,
            next_action=rank_step.next_action or "稍后重试",
        )
        return outcome
    if not ranked:
        error = "酒店价格不可用：未找到候选酒店"
        rank_step = StepResult(
            step="rank",
            status="failed",
            error=error,
            retryable=False,
            next_action="放宽预算、调整日期或换城市后重试",
        )
        steps.append(rank_step)
        _emit(on_event, _step_payload(rank_step))
        outcome = ResearchOutcome(
            status="failed",
            card=None,
            steps=steps,
            error=error,
            next_action=rank_step.next_action,
        )
        _emit_research_failed(
            on_event,
            step="rank",
            error=error,
            retryable=False,
            next_action=rank_step.next_action or "放宽预算、调整日期或换城市后重试",
        )
        return outcome

    total_cost = 0.0
    card: DecisionCard | None = None
    if llm is not None:
        budget = remaining()
        if budget <= 0:
            steps.append(_skipped("synthesize", on_event))
        else:
            cost_samples: list[float] = []

            def _synthesize() -> DecisionCard:
                candidate, cost, error = synthesize_card(
                    brief, ranked, context, web_results, pages, llm=llm, model=model
                )
                cost_samples.append(cost)
                if candidate is None:
                    raise _SynthesisFailed(error or "synthesis returned no card")
                return candidate

            result, value = _call(
                "synthesize",
                _synthesize,
                min(STEP_TIMEOUTS["synthesize"], budget),
                on_event,
            )
            steps.append(result)
            if result.status == "ok":
                card = value
                total_cost = cost_samples[-1] if cost_samples else 0.0
            elif result.error.startswith("timeout after"):
                # The worker may still finish later; do not race it for cost.
                total_cost = 0.0
            elif cost_samples:
                total_cost = cost_samples[-1]
    if card is None:
        card = template_card(
            brief,
            ranked,
            context,
            web_results,
            model=f"template:{model}" if llm is not None else model,
            cost_cny=total_cost,
        )

    # Page extraction is best-effort: candidate failures are tolerated once we
    # have max_pages usable pages for synthesis.
    pages_complete = max_pages > 0 and len(pages) >= max_pages
    degraded = any(
        step.status != "ok"
        and not (pages_complete and step.step.startswith("page_"))
        for step in steps
    )
    outcome = ResearchOutcome(
        status="partial" if degraded else "ready",
        card=card,
        steps=steps,
    )
    _emit(on_event, {
        "type": "card_ready",
        "card_id": card.card_id,
        "share_id": card.share_id,
        "status": outcome.status,
    })
    return outcome
