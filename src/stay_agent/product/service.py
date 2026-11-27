from __future__ import annotations

import json

from ..config import Settings
from ..llm import DeepSeekClient
from ..sources.base import SnapshotStore
from .context import CityEvents, CityTraffic, CityWeather
from .hotels import SerpApiGoogleHotels
from .models import TripBrief
from .pagefetch import ArticleFetcher
from .pipeline import ResearchOutcome, run_research
from .websearch import BochaSearch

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
    providers = payload.get("providers")
    if not isinstance(providers, list):
        return True
    return provider in providers


class ResearchService:
    """Wire product providers and LLM from settings."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        store = build_snapshot_store(settings)
        self.store = store
        can_replay = store is not None and not store.record
        can_replay_web = can_replay and _snapshot_has_provider(store, "bocha-web")
        self.hotels = SerpApiGoogleHotels(
            settings.serpapi_api_key,
            store=store,
            timeout_s=PROVIDER_TIMEOUTS["hotels"],
            retries=1,
        )
        self.weather = CityWeather(
            store=store,
            timeout_s=PROVIDER_TIMEOUTS["weather"],
            retries=1,
        )
        self.traffic = (
            CityTraffic(
                settings.amap_api_key,
                store=store,
                timeout_s=PROVIDER_TIMEOUTS["traffic"],
                retries=1,
            )
            if settings.amap_api_key or can_replay
            else None
        )
        self.events = CityEvents(
            settings.serpapi_api_key,
            store=store,
            timeout_s=PROVIDER_TIMEOUTS["events"],
            retries=1,
        )
        if settings.data_source == "replay":
            use_web = can_replay_web
        else:
            use_web = bool(settings.bocha_api_key)
        self.websearch = (
            BochaSearch(
                settings.bocha_api_key,
                base_url=settings.bocha_base_url,
                store=store,
                timeout_s=PROVIDER_TIMEOUTS["web"],
                retries=1,
            )
            if use_web
            else None
        )
        self.pagefetch = (
            None
            if settings.data_source == "replay"
            else ArticleFetcher(timeout_s=PROVIDER_TIMEOUTS["page"])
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

    def research(self, brief: TripBrief) -> ResearchOutcome:
        return run_research(
            brief,
            hotels=self.hotels,
            weather=self.weather,
            traffic=self.traffic,
            events=self.events,
            websearch=self.websearch,
            pagefetch=self.pagefetch,
            llm=self.llm,
            model=self.settings.model if self.llm is not None else "scripted",
            web_results_limit=self.settings.product_web_results,
            max_pages=self.settings.product_max_pages,
        )
