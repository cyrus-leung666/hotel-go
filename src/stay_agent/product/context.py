from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import date, datetime, timedelta
from typing import Any

import httpx

from ..sources.base import (
    ConfigurationError,
    SnapshotStore,
    SourceError,
    fetch_json,
    utc_now,
)
from ..sources.geo import amap_location
from ..sources.weather import weather_label
from .adapters.base import CachedAdapter, Freshness
from .cache import ProviderCache
from .cities import City, get_city
from .quota import QuotaLedger


def _number(value: Any) -> float | None:
    """Best-effort numeric coercion for loosely typed provider payloads."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
        if match:
            return float(match.group())
    return None


def _element(values: Any, index: int) -> Any:
    if isinstance(values, list) and index < len(values):
        return values[index]
    return None


def _int_or(value: Any, default: int) -> int:
    number = _number(value)
    return int(number) if number is not None else default


class CityWeather(CachedAdapter):
    """Open-Meteo forecast at city centre (no API key).

    Open-Meteo end dates are inclusive, so a stay from ``checkin`` to
    ``checkout`` covers ``checkin`` through ``checkout - 1 day``.
    """

    # Bump cache_version whenever _fetch output shape/semantics change;
    # cached payloads are already processed.
    provider_name = "open-meteo-weather"
    snapshot_source = "open-meteo-city"
    operations = ("forecast",)
    cache_ttl_s = 3 * 3600

    BASE_URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(
        self,
        *,
        store: SnapshotStore | None = None,
        cache: ProviderCache | None = None,
        quota: QuotaLedger | None = None,
        cache_mode: str = "live",
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 10.0,
        retries: int = 2,
    ) -> None:
        super().__init__(
            store=store, cache=cache, quota=quota, cache_mode=cache_mode
        )
        self.transport = transport
        self.timeout_s = timeout_s
        self.retries = retries

    def fetch(self, city: str, checkin: str, checkout: str) -> dict[str, Any]:
        config = get_city(city)
        args = {"city": city, "checkin": checkin, "checkout": checkout}
        return self._cached(
            "forecast",
            args,
            lambda: self._fetch(config, checkin, checkout),
            lambda payload, freshness: payload,
        )

    def _fetch(self, config: City, checkin: str, checkout: str) -> dict[str, Any]:
        start = date.fromisoformat(checkin)
        end = date.fromisoformat(checkout)
        if end <= start:
            raise SourceError("checkout must be after checkin")
        end_inclusive = end - timedelta(days=1)
        payload = fetch_json(
            self.BASE_URL,
            params={
                "latitude": config.center[0],
                "longitude": config.center[1],
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
                "timezone": "Asia/Shanghai",
                "start_date": start.isoformat(),
                "end_date": end_inclusive.isoformat(),
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
            retries=self.retries,
        )
        daily = payload.get("daily")
        if not isinstance(daily, dict):
            raise SourceError("unexpected open-meteo response: daily is not an object")
        times = daily.get("time")
        if not isinstance(times, list):
            raise SourceError("unexpected open-meteo response: time is not a list")
        codes = daily.get("weather_code")
        highs = daily.get("temperature_2m_max")
        lows = daily.get("temperature_2m_min")
        precips = daily.get("precipitation_sum")
        days: list[dict[str, Any]] = []
        for index, day in enumerate(times):
            if not isinstance(day, str):
                continue
            code = _int_or(_element(codes, index), -1)
            days.append({
                "date": day,
                "weather_code": code,
                "condition": weather_label(code),
                "temp_max_c": _number(_element(highs, index)),
                "temp_min_c": _number(_element(lows, index)),
                "precip_mm": _number(_element(precips, index)),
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


class CityTraffic(CachedAdapter):
    """Amap driving route: user origin (or the city's main station) → city centre."""

    # Bump cache_version whenever _fetch output shape/semantics change;
    # cached payloads are already processed.
    provider_name = "amap-traffic"
    snapshot_source = "amap-city"
    operations = ("route",)
    cache_ttl_s = 3600

    GEO_URL = "https://restapi.amap.com/v3/geocode/geo"
    DRIVE_URL = "https://restapi.amap.com/v3/direction/driving"

    def __init__(
        self,
        api_key: str,
        *,
        store: SnapshotStore | None = None,
        cache: ProviderCache | None = None,
        quota: QuotaLedger | None = None,
        cache_mode: str = "live",
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 15.0,
        retries: int = 2,
    ) -> None:
        super().__init__(
            store=store, cache=cache, quota=quota, cache_mode=cache_mode
        )
        self.api_key = api_key
        self.transport = transport
        self.timeout_s = timeout_s
        self.retries = retries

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
            "origin_text": origin_text,
            "destination_text": destination_text,
        }
        return self._cached(
            "route",
            args,
            lambda: self._fetch(config, origin_text, destination_text),
            lambda payload, freshness: payload,
        )

    def _fetch(self, config: City, origin_text: str, destination_text: str) -> dict[str, Any]:
        if not self.api_key:
            raise ConfigurationError("AMAP_API_KEY is not configured")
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
            retries=self.retries,
        )
        if str(payload.get("status")) != "1":
            raise SourceError(f"amap error: {payload.get('info')!r}")
        route = payload.get("route")
        if not isinstance(route, dict):
            raise SourceError("unexpected amap response: route is not an object")
        paths = route.get("paths")
        if not isinstance(paths, list):
            raise SourceError("unexpected amap response: paths is not a list")
        path = next((item for item in paths if isinstance(item, dict)), None)
        if path is None:
            raise SourceError("amap returned no driving route")
        distance_m = _number(path.get("distance"))
        duration_s = _number(path.get("duration"))
        if distance_m is None or duration_s is None:
            raise SourceError("amap returned an invalid route")
        distance_km = round(distance_m / 1000, 2)
        duration_min = round(duration_s / 60, 1)
        return {
            "city": config.name,
            "summary": f"{origin_text}→{destination_text} 约 {duration_min:.0f} 分钟",
            "origin": origin_text,
            "destination": destination_text,
            "distance_km": distance_km,
            "duration_min": duration_min,
            "traffic_lights": _int_or(path.get("traffic_lights"), 0),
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
            retries=self.retries,
        )
        if str(payload.get("status")) != "1":
            raise SourceError(f"amap geocode error: {payload.get('info')!r}")
        geocodes = payload.get("geocodes")
        if (
            not isinstance(geocodes, list)
            or not geocodes
            or not isinstance(geocodes[0], dict)
        ):
            raise SourceError(f"amap could not geocode: {text!r}")
        location = geocodes[0].get("location")
        if not isinstance(location, str) or not location:
            raise SourceError(f"amap could not geocode: {text!r}")
        return location


class CityEvents(CachedAdapter):
    """Google Events via SerpApi at English city level."""

    # Bump cache_version whenever _fetch output shape/semantics change;
    # cached payloads are already processed.
    provider_name = "serpapi-google-events"
    snapshot_source = "serpapi-google-events-city"
    operations = ("search",)
    cache_ttl_s = 24 * 3600
    quota_provider = "serpapi"

    BASE_URL = "https://serpapi.com/search.json"

    def __init__(
        self,
        api_key: str,
        *,
        store: SnapshotStore | None = None,
        cache: ProviderCache | None = None,
        quota: QuotaLedger | None = None,
        cache_mode: str = "live",
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 20.0,
        retries: int = 1,
    ) -> None:
        super().__init__(
            store=store, cache=cache, quota=quota, cache_mode=cache_mode
        )
        self.api_key = api_key
        self.transport = transport
        self.timeout_s = timeout_s
        self.retries = retries

    def search(self, city: str, start: str, end: str) -> dict[str, Any]:
        config = get_city(city)
        args = {"city": city, "start": start, "end": end}
        return self._cached(
            "search",
            args,
            lambda: self._fetch(config, start, end),
            lambda payload, freshness: payload,
        )

    def _fetch(self, config: City, start: str, end: str) -> dict[str, Any]:
        if not self.api_key:
            raise ConfigurationError("SERPAPI_API_KEY is not configured")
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
            retries=self.retries,
        )
        error = payload.get("error")
        if error and not _is_no_results(str(error)):
            raise SourceError(f"serpapi google_events error: {error}")
        results = payload.get("events_results")
        if results is None:
            results = []
        if not isinstance(results, list):
            raise SourceError(
                "unexpected serpapi google_events response: events_results is not a list"
            )
        window_start = date.fromisoformat(start)
        events: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in results:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            date_info = item.get("date")
            date_info = date_info if isinstance(date_info, dict) else {}
            start_date = _parse_event_date(
                str(date_info.get("start_date") or ""), window_start
            )
            if not start_date or not (start <= start_date < end):
                continue
            venue_info = item.get("venue")
            venue_info = venue_info if isinstance(venue_info, dict) else {}
            venue_name = str(venue_info.get("name") or "").strip()
            if not venue_name:
                address = item.get("address")
                if isinstance(address, list) and address:
                    venue_name = str(address[0])
                elif isinstance(address, str):
                    venue_name = address
            link = str(item.get("link") or "")
            event_id = "evt-" + hashlib.sha1(
                f"{title}|{start_date}|{venue_name}|{link}".encode("utf-8")
            ).hexdigest()[:12]
            if event_id in seen:
                continue
            seen.add(event_id)
            events.append({
                "id": event_id,
                "title": title,
                "start": start_date,
                "date_text": str(date_info.get("when") or "") or start_date,
                "venue": venue_name,
                "link": link,
                "description": str(item.get("description") or ""),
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


def _parse_event_date(text: str, window_start: date) -> str:
    text = (text or "").strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%d", "%b %d, %Y", "%B %d, %Y", "%b %d", "%B %d"):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        try:
            if "%Y" not in fmt:
                parsed = parsed.replace(year=window_start.year)
                if parsed.date() < window_start:
                    parsed = parsed.replace(year=window_start.year + 1)
        except ValueError:
            continue
        return parsed.date().isoformat()
    return ""
