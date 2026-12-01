from __future__ import annotations

import json
import logging
from datetime import date
from typing import Any, Callable, Literal

from ..config import Settings
from ..llm import DeepSeekClient
from ..sources.base import SnapshotStore
from .cache import ProviderCache
from .context import CityEvents, CityTraffic, CityWeather
from .hotels import SerpApiGoogleHotels
from .models import TripBrief
from .pagefetch import ArticleFetcher
from .pipeline import ResearchOutcome, StepResult, run_research
from .quota import QuotaDecision, QuotaLedger
from .websearch import BochaSearch

logger = logging.getLogger(__name__)

# Nominal provider budgets: timeout x attempts (+ backoff), kept below the
# hard pipeline step budgets (STEP_TIMEOUTS in pipeline.py); retries=1 means
# two attempts. httpx timeouts are per-phase, so _call's step timeout remains
# the hard upper bound.
PROVIDER_TIMEOUTS = {
    "hotels": 10.0,  # nominal 20.5s < 25s
    "weather": 3.0,  # nominal 6.5s < 10s
    "traffic": 2.0,  # 3 requests x 4.5s = 13.5s < 15s
    "events": 8.0,  # nominal 16.5s < 20s
    "web": 8.0,  # nominal 16.5s < 20s
    "page": 2.0,  # up to 4 hops, nominal 8s < 10s (DNS/parse extra)
    "synthesize": 12.0,  # 2 chat calls x 24.5s = 49s < 60s
}


def build_snapshot_store(settings: Settings) -> SnapshotStore | None:
    if settings.data_source == "replay":
        if not settings.snapshot_id:
            raise ValueError("replay mode requires --snapshot (STAY_SNAPSHOT_ID)")
        return SnapshotStore(settings.snapshot_dir, settings.snapshot_id, record=False)
    if settings.data_source == "live" and settings.record_snapshot:
        if not settings.snapshot_id:
            raise ValueError("record mode requires --snapshot (STAY_SNAPSHOT_ID)")
        return SnapshotStore(settings.snapshot_dir, settings.snapshot_id, record=True)
    return None


def _snapshot_has_provider(store: SnapshotStore, provider: str) -> bool:
    """Use the manifest to replay only providers that were recorded.

    Older snapshots without a manifest are attempted as-is.
    """
    path = store.dir / "manifest.json"
    if not path.exists():
        return True
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    if not isinstance(payload, dict):
        return True
    providers = payload.get("providers")
    if not isinstance(providers, list):
        return True
    return provider in providers


def snapshot_as_of(settings: Settings) -> date | None:
    """Recording date pinned for replay-time trip validation."""
    if not settings.snapshot_id:
        return None
    path = settings.snapshot_dir / settings.snapshot_id / "manifest.json"
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    raw = payload.get("as_of") or payload.get("created_at")
    if not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


class ResearchService:
    """Wire product providers and LLM from settings."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        store = build_snapshot_store(settings)
        self.store = store
        self.cache: ProviderCache | None = None
        self.quota: QuotaLedger | None = None
        self.cache_mode: Literal["live", "bypass"] = (
            "bypass" if settings.record_snapshot else "live"
        )
        if settings.data_source == "live":
            self.quota = QuotaLedger.from_settings(settings)
            if settings.cache_enabled and not settings.record_snapshot:
                self.cache = ProviderCache(
                    settings.cache_db_path,
                    lease_wait_s=settings.cache_lease_wait_s,
                )
            if settings.serpapi_quota_sync:
                self.quota.maybe_sync_serpapi(settings.serpapi_api_key)
        can_replay = store is not None and not store.record
        replay = settings.data_source == "replay" and can_replay
        if replay and not _snapshot_has_provider(store, "serpapi-hotels"):
            raise ValueError("snapshot has no hotel fixtures (serpapi-hotels)")
        self.hotels = SerpApiGoogleHotels(
            settings.serpapi_api_key,
            store=store,
            cache=self.cache,
            quota=self.quota,
            cache_mode=self.cache_mode,
            timeout_s=PROVIDER_TIMEOUTS["hotels"],
            retries=1,
        )
        weather_on = (
            _snapshot_has_provider(store, "open-meteo-weather")
            if replay
            else True
        )
        self.weather = (
            CityWeather(
                store=store,
                cache=self.cache,
                quota=self.quota,
                cache_mode=self.cache_mode,
                timeout_s=PROVIDER_TIMEOUTS["weather"],
                retries=1,
            )
            if weather_on
            else None
        )
        traffic_on = (
            _snapshot_has_provider(store, "amap-traffic")
            if replay
            else bool(settings.amap_api_key)
        )
        self.traffic = (
            CityTraffic(
                settings.amap_api_key,
                store=store,
                cache=self.cache,
                quota=self.quota,
                cache_mode=self.cache_mode,
                timeout_s=PROVIDER_TIMEOUTS["traffic"],
                retries=1,
            )
            if traffic_on
            else None
        )
        events_on = (
            _snapshot_has_provider(store, "serpapi-events")
            if replay
            else bool(settings.serpapi_api_key)
        )
        self.events = (
            CityEvents(
                settings.serpapi_api_key,
                store=store,
                cache=self.cache,
                quota=self.quota,
                cache_mode=self.cache_mode,
                timeout_s=PROVIDER_TIMEOUTS["events"],
                retries=1,
            )
            if events_on
            else None
        )
        use_web = (
            _snapshot_has_provider(store, "bocha-web")
            if replay
            else bool(settings.bocha_api_key)
        )
        self.websearch = (
            BochaSearch(
                settings.bocha_api_key,
                base_url=settings.bocha_base_url,
                store=store,
                cache=self.cache,
                quota=self.quota,
                cache_mode=self.cache_mode,
                timeout_s=PROVIDER_TIMEOUTS["web"],
                retries=1,
            )
            if use_web
            else None
        )
        self.pagefetch = (
            None
            if settings.data_source == "replay"
            else ArticleFetcher(
                timeout_s=PROVIDER_TIMEOUTS["page"],
                cache=self.cache,
                quota=self.quota,
                cache_mode=self.cache_mode,
            )
        )
        self.llm = (
            None
            if settings.fake_llm or not settings.deepseek_api_key
            else DeepSeekClient(
                settings.deepseek_api_key,
                settings.deepseek_base_url,
                settings.model,
                PROVIDER_TIMEOUTS["synthesize"],
                retries=1,
            )
        )

    def research(
        self,
        brief: TripBrief,
        *,
        on_event: Callable[[dict[str, Any]], None] | None = None,
    ) -> ResearchOutcome:
        llm = self.llm
        if llm is not None and self.quota is not None:
            if (
                self.quota.cost_decision("deepseek", self.settings.cost_cap_cny)
                != QuotaDecision.ALLOW
            ):
                logger.warning(
                    "deepseek monthly budget exhausted; using template card"
                )
                llm = None
        outcome = run_research(
            brief,
            hotels=self.hotels,
            weather=self.weather,
            traffic=self.traffic,
            events=self.events,
            websearch=self.websearch,
            pagefetch=self.pagefetch,
            llm=llm,
            model=self.settings.model if llm is not None else "scripted",
            web_results_limit=self.settings.product_web_results,
            max_pages=self.settings.product_max_pages,
            on_event=on_event,
        )
        if (
            self.quota is not None
            and llm is not None
            and outcome.card is not None
        ):
            # Post-hoc accounting: a locked DB or a bad cost value must not
            # discard an already-paid card.
            try:
                self.quota.record_cost("deepseek", outcome.card.cost_cny)
            except Exception:  # noqa: BLE001 - cost tracking is best-effort
                logger.warning("failed to record deepseek cost", exc_info=True)
        # Missing optional live providers are disabled in __init__; record the
        # gap so a card with no web/traffic context is never reported ready.
        missing: list[tuple[str, str]] = []
        if self.settings.data_source == "live":
            if self.traffic is None:
                missing.append(("traffic", "STAY_AMAP_API_KEY"))
            if self.websearch is None:
                missing.append(("web_1", "STAY_BOCHA_API_KEY"))
        if missing and outcome.status != "failed":
            for step, key in missing:
                outcome.steps.append(
                    StepResult(
                        step=step,
                        status="skipped",
                        error=f"{key} 未配置",
                        retryable=False,
                        next_action="配置该 key 后重试",
                    )
                )
            outcome.status = "partial"
        return outcome
