from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .base import (
    EventSource,
    HotelSource,
    SnapshotStore,
    TrafficSource,
    WeatherSource,
)

SOURCE_MODES = ("synthetic", "live", "replay")


@dataclass
class SourceBundle:
    """Optional live/replay adapters injected into ToolRegistry.

    ``None`` entries keep the corresponding tool on the synthetic path.
    """

    mode: str = "synthetic"
    snapshot: SnapshotStore | None = None
    weather: WeatherSource | None = None
    traffic: TrafficSource | None = None
    events: EventSource | None = None
    hotels: HotelSource | None = None
    providers: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
