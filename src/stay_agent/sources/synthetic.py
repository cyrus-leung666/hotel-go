from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DEFAULT_CONTEXT_PATH = Path("data/synthetic_context.json")


class SyntheticContext:
    """Deterministic weather/traffic/events fixtures for offline mode."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path or DEFAULT_CONTEXT_PATH)
        self._data: dict[str, Any] | None = None

    def load(self) -> dict[str, Any]:
        if self._data is None:
            if not self.path.exists():
                raise FileNotFoundError(f"synthetic context not found: {self.path}")
            self._data = json.loads(self.path.read_text(encoding="utf-8"))
        return self._data

    @property
    def as_of(self) -> str:
        return str(self.load().get("as_of", ""))

    def weather(self, district: str, dates: list[str]) -> dict[str, Any]:
        rows = [
            row
            for row in self.load().get("weather", {}).get(district, [])
            if row["date"] in dates
        ]
        if not rows:
            raise ValueError(f"no synthetic weather for {district} on {dates[0]}..{dates[-1]}")
        return {
            "district": district,
            "days": rows,
            "source": "synthetic",
            "fetched_at": self.as_of,
        }

    def traffic(
        self,
        district: str,
        origin: str | None = None,
        destination: str | None = None,
        depart_at: str | None = None,
    ) -> dict[str, Any]:
        routes = self.load().get("traffic", {}).get(district, [])
        if origin:
            routes = [r for r in routes if origin in r.get("origin", "")]
        if destination:
            routes = [r for r in routes if destination in r.get("destination", "")]
        if not routes:
            raise ValueError(f"no synthetic traffic for {district} ({origin} -> {destination})")
        return {
            "district": district,
            "origin": origin,
            "destination": destination,
            "depart_at": depart_at,
            "routes": routes[:3],
            "source": "synthetic",
            "fetched_at": self.as_of,
        }

    def events(
        self,
        district: str,
        start: str,
        end: str,
        category: str | None = None,
    ) -> dict[str, Any]:
        rows = []
        for event in self.load().get("events", []):
            if event.get("district") != district:
                continue
            if event.get("start", "") >= end or event.get("end", "") < start:
                continue
            if category and category not in event.get("category", ""):
                continue
            rows.append(event)
        rows.sort(key=lambda item: (item.get("start", ""), item.get("id", "")))
        return {
            "district": district,
            "start": start,
            "end": end,
            "category": category,
            "count": len(rows),
            "events": rows,
            "source": "synthetic",
            "fetched_at": self.as_of,
        }
