from __future__ import annotations

from .base import (
    EventSource,
    HotelSource,
    SnapshotMissing,
    SnapshotStore,
    SourceError,
    TrafficSource,
    WeatherSource,
    canonical_json,
    fetch_json,
    record_or_replay,
    snapshot_key,
    utc_now,
)
from .bundle import SOURCE_MODES, SourceBundle
from .events import SerpApiEvents
from .hotels import SerpApiHotels
from .synthetic import SyntheticContext
from .traffic import AmapTraffic
from .weather import OpenMeteoWeather


def build_sources(settings):
    # Imported lazily to avoid a package import cycle.
    from .factory import build_sources as _build_sources

    return _build_sources(settings)


__all__ = [
    "AmapTraffic",
    "EventSource",
    "HotelSource",
    "OpenMeteoWeather",
    "SOURCE_MODES",
    "SerpApiEvents",
    "SerpApiHotels",
    "SnapshotMissing",
    "SnapshotStore",
    "SourceBundle",
    "SourceError",
    "SyntheticContext",
    "TrafficSource",
    "WeatherSource",
    "build_sources",
    "canonical_json",
    "fetch_json",
    "record_or_replay",
    "snapshot_key",
    "utc_now",
]
