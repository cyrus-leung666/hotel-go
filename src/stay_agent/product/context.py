from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

import httpx

from ..sources.base import (
    SnapshotStore,
    SourceError,
    fetch_json,
    record_or_replay,
    snapshot_key,
    utc_now,
)
from ..sources.geo import amap_location
from ..sources.weather import weather_label
from .cities import City, get_city


class CityWeather:
    """Open-Meteo forecast at city centre (no API key)."""

    BASE_URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(
        self,
        *,
        store: SnapshotStore | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 10.0,
    ) -> None:
        self.store = store
        self.transport = transport
        self.timeout_s = timeout_s

    def fetch(self, city: str, checkin: str, checkout: str) -> dict[str, Any]:
        config = get_city(city)
        args = {"city": city, "checkin": checkin, "checkout": checkout}
        key = snapshot_key("open-meteo-city", "forecast", args)
        return record_or_replay(
            self.store, key, lambda: self._fetch(config, checkin, checkout)
        )

    def _fetch(self, config: City, checkin: str, checkout: str) -> dict[str, Any]:
        payload = fetch_json(
            self.BASE_URL,
            params={
                "latitude": config.center[0],
                "longitude": config.center[1],
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
                "timezone": "Asia/Shanghai",
                "start_date": checkin,
                "end_date": checkout,
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        daily = payload.get("daily") or {}
        times = daily.get("time") or []
        codes = daily.get("weather_code") or []
        highs = daily.get("temperature_2m_max") or []
        lows = daily.get("temperature_2m_min") or []
        days: list[dict[str, Any]] = []
        for index, day in enumerate(times):
            code = int(codes[index]) if index < len(codes) and codes[index] is not None else -1
            days.append({
                "date": day,
                "weather_code": code,
                "condition": weather_label(code),
                "temp_max_c": highs[index] if index < len(highs) else None,
                "temp_min_c": lows[index] if index < len(lows) else None,
            })
        if not days:
            raise SourceError("open-meteo returned no daily data")
        common = Counter(day["condition"] for day in days).most_common(1)[0][0]
        low_values = [day["temp_min_c"] for day in days if day["temp_min_c"] is not None]
        high_values = [day["temp_max_c"] for day in days if day["temp_max_c"] is not None]
        if low_values and high_values:
            summary = f"{common}，{min(low_values):.0f}–{max(high_values):.0f}°C"
        else:
            summary = common
        return {
            "city": config.name,
            "summary": summary,
            "days": days,
            "source": "open-meteo",
            "fetched_at": utc_now(),
        }


class CityTraffic:
    """Amap driving route: user origin (or the city's main station) → city centre."""

    GEO_URL = "https://restapi.amap.com/v3/geocode/geo"
    DRIVE_URL = "https://restapi.amap.com/v3/direction/driving"

    def __init__(
        self,
        api_key: str,
        *,
        store: SnapshotStore | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        self.api_key = api_key
        self.store = store
        self.transport = transport
        self.timeout_s = timeout_s

    def route(
        self,
        city: str,
        origin: str | None = None,
        destination: str | None = None,
    ) -> dict[str, Any]:
        config = get_city(city)
        origin_text = origin or config.default_origin
        destination_text = destination or f"{city}市中心"
        args = {
            "city": city,
            "origin": origin_text,
            "destination": destination_text,
        }
        key = snapshot_key("amap-city", "route", args)
        return record_or_replay(
            self.store, key, lambda: self._fetch(config, origin_text, destination_text)
        )

    def _fetch(self, config: City, origin_text: str, destination_text: str) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("AMAP_API_KEY is not configured")
        payload = fetch_json(
            self.DRIVE_URL,
            params={
                "origin": self._location(origin_text, config),
                "destination": self._location(destination_text, config),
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
        return {
            "city": config.name,
            "summary": f"{origin_text}→{destination_text} 约 {duration_min:.0f} 分钟",
            "origin": origin_text,
            "destination": destination_text,
            "distance_km": distance_km,
            "duration_min": duration_min,
            "traffic_lights": int(path.get("traffic_lights", 0) or 0),
            "source": "amap",
            "fetched_at": utc_now(),
        }

    def _location(self, text: str, config: City) -> str:
        if text == f"{config.name}市中心":
            return amap_location(config.center)
        if text == config.default_origin:
            return amap_location(config.default_origin_point)
        payload = fetch_json(
            self.GEO_URL,
            params={"address": text, "city": config.amap_city, "key": self.api_key},
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        if str(payload.get("status")) != "1":
            raise SourceError(f"amap geocode error: {payload.get('info')!r}")
        geocodes = payload.get("geocodes") or []
        if not geocodes:
            raise SourceError(f"amap could not geocode: {text!r}")
        return str(geocodes[0]["location"])


class CityEvents:
    """Google Events via SerpApi at English city level."""

    BASE_URL = "https://serpapi.com/search.json"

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

    def search(self, city: str, start: str, end: str) -> dict[str, Any]:
        config = get_city(city)
        args = {"city": city, "start": start, "end": end}
        key = snapshot_key("serpapi-google-events-city", "search", args)
        return record_or_replay(
            self.store, key, lambda: self._fetch(config, start, end)
        )

    def _fetch(self, config: City, start: str, end: str) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("SERPAPI_API_KEY is not configured")
        payload = fetch_json(
            self.BASE_URL,
            params={
                "engine": "google_events",
                "q": f"{config.english} events",
                "location": f"{config.english}, China",
                "gl": "cn",
                "hl": "zh-cn",
                "api_key": self.api_key,
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        error = payload.get("error")
        if error and not _is_no_results(str(error)):
            raise SourceError(f"serpapi google_events error: {error}")
        events: list[dict[str, Any]] = []
        for item in payload.get("events_results") or []:
            date_info = item.get("date") or {}
            start_date = _parse_event_date(
                str(date_info.get("start_date") or ""), int(start[:4])
            )
            if not start_date or not (start <= start_date < end):
                continue
            events.append({
                "id": str(item.get("title") or ""),
                "title": str(item.get("title") or ""),
                "start": start_date,
                "date_text": str(date_info.get("when") or ""),
                "venue": str((item.get("venue") or {}).get("name") or ""),
                "link": str(item.get("link") or ""),
                "source": "serpapi-google-events",
            })
        return {
            "city": config.name,
            "summary": f"同期有 {len(events)} 场活动" if events else "暂无活动数据",
            "count": len(events),
            "events": events,
            "source": "serpapi-google-events",
            "fetched_at": utc_now(),
        }


def _is_no_results(message: str) -> bool:
    lowered = message.lower()
    return (
        "hasn't returned any results" in lowered
        or "has not returned any results" in lowered
    )


def _parse_event_date(text: str, default_year: int) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%b %d", "%B %d"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        if "%Y" not in fmt:
            parsed = parsed.replace(year=default_year)
        return parsed.date().isoformat()
    return ""
