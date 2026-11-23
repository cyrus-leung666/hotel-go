from __future__ import annotations

from .base import SnapshotStore, SourceError
from .bundle import SOURCE_MODES, SourceBundle
from .events import SerpApiEvents
from .hotels import SerpApiHotels
from .traffic import AmapTraffic
from .weather import OpenMeteoWeather


def build_sources(settings) -> SourceBundle:
    """Build the source bundle for synthetic, live or replay mode."""
    mode = settings.data_source
    if mode not in SOURCE_MODES:
        raise SourceError(
            f"unknown data_source={mode!r}; expected one of {', '.join(SOURCE_MODES)}"
        )
    if mode == "synthetic":
        return SourceBundle(mode="synthetic")
    if settings.record_snapshot and not settings.snapshot_id:
        raise SourceError("--record requires --snapshot <id>")

    snapshot = None
    if settings.snapshot_id:
        if mode == "live" and not settings.record_snapshot:
            raise SourceError(
                "live mode with snapshot_id requires record_snapshot=true; "
                "omit snapshot_id to run live without recording"
            )
        snapshot = SnapshotStore(
            settings.snapshot_dir,
            settings.snapshot_id,
            record=(mode == "live" and settings.record_snapshot),
        )
    elif mode == "replay":
        raise SourceError("data_source=replay requires STAY_SNAPSHOT_ID")

    # Replay must work offline: adapters only check keys when they actually
    # fetch, and record_or_replay short-circuits to the fixture first.
    replay_key = "replay" if mode == "replay" else ""
    providers = ["open-meteo", "amap", "serpapi-google-hotels", "serpapi-google-events"]
    return SourceBundle(
        mode=mode,
        snapshot=snapshot,
        weather=OpenMeteoWeather(store=snapshot),
        traffic=AmapTraffic(settings.amap_api_key or replay_key, store=snapshot),
        events=SerpApiEvents(settings.serpapi_api_key or replay_key, store=snapshot),
        hotels=SerpApiHotels(settings.serpapi_api_key or replay_key, store=snapshot),
        providers=providers,
        metadata={
            "snapshot_id": settings.snapshot_id,
            "record_snapshot": settings.record_snapshot,
        },
    )
