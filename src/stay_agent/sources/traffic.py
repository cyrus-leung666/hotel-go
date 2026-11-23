from __future__ import annotations

from typing import Any

import httpx

from .base import (
    SnapshotStore,
    SourceError,
    fetch_json,
    record_or_replay,
    snapshot_key,
    utc_now,
)
from .geo import CITY_CENTER, amap_location, coords_for


class AmapTraffic:
    """Amap (高德) driving route estimate. Free tier: 5k route calls/day."""

    GEO_URL = "https://restapi.amap.com/v3/geocode/geo"
    DRIVE_URL = "https://restapi.amap.com/v3/direction/driving"

    def __init__(
        self,
        api_key: str,
        *,
        store: SnapshotStore | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        self.api_key = api_key
        self.store = store
        self.transport = transport
        self.timeout_s = timeout_s

    def route(
        self,
        district: str,
        origin: str | None = None,
        destination: str | None = None,
        depart_at: str | None = None,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("AMAP_API_KEY is not configured")
        try:
            coords_for(district)
        except KeyError as exc:
            raise SourceError(str(exc)) from exc
        args = {
            "district": district,
            "origin": origin or "",
            "destination": destination or "",
            "depart_at": depart_at or "",
        }
        key = snapshot_key("amap", "route", args)
        return record_or_replay(
            self.store, key, lambda: self._fetch(district, origin, destination, depart_at)
        )

    def _fetch(
        self,
        district: str,
        origin: str | None,
        destination: str | None,
        depart_at: str | None,
    ) -> dict[str, Any]:
        origin_text = origin or f"{district}中心"
        destination_text = destination or "深圳市民中心"
        origin_loc = self._geocode(origin_text, district)
        destination_loc = self._geocode(destination_text, district)
        payload = fetch_json(
            self.DRIVE_URL,
            params={
                "origin": origin_loc,
                "destination": destination_loc,
                "extensions": "all",
                "strategy": 0,
                "key": self.api_key,
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        if str(payload.get("status")) != "1":
            raise SourceError(f"amap error: {payload.get('info')!r}")
        paths = (payload.get("route") or {}).get("paths") or []
        if not paths:
            raise SourceError("amap returned no driving route")
        path = paths[0]
        distance_km = round(float(path.get("distance", 0)) / 1000, 2)
        duration_min = round(float(path.get("duration", 0)) / 60, 1)
        free_flow_min = distance_km / 35 * 60
        ratio = duration_min / free_flow_min if free_flow_min else 0.0
        if ratio < 1.15:
            congestion = "light"
        elif ratio < 1.5:
            congestion = "moderate"
        else:
            congestion = "heavy"
        return {
            "district": district,
            "origin": origin_text,
            "destination": destination_text,
            "depart_at": depart_at,
            "routes": [
                {
                    "origin": origin_text,
                    "destination": destination_text,
                    "distance_km": distance_km,
                    "duration_min": duration_min,
                    "congestion": congestion,
                    "traffic_lights": int(path.get("traffic_lights", 0) or 0),
                }
            ],
            "source": "amap",
            "fetched_at": utc_now(),
            "note": "Amap driving API does not accept a departure time; duration reflects live traffic at call time."
            if depart_at
            else "Duration reflects live traffic at call time.",
        }

    def _geocode(self, address: str, district: str) -> str:
        for known, point in (
            (district, coords_for(district)),
            ("深圳市民中心", CITY_CENTER),
        ):
            if address == known:
                return amap_location(point)
        payload = fetch_json(
            self.GEO_URL,
            params={"address": address, "city": "深圳", "key": self.api_key},
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        if str(payload.get("status")) != "1":
            raise SourceError(f"amap geocode error: {payload.get('info')!r}")
        geocodes = payload.get("geocodes") or []
        if not geocodes:
            raise SourceError(f"amap could not geocode: {address!r}")
        return str(geocodes[0]["location"])
