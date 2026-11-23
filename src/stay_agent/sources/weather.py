from __future__ import annotations

from datetime import date, timedelta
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
from .geo import SHENZHEN_COORDS, coords_for

_WEATHER_LABELS = {
    0: "晴",
    1: "晴间多云",
    2: "多云",
    3: "阴",
    45: "雾",
    48: "雾凇",
    51: "小毛毛雨",
    53: "毛毛雨",
    55: "强毛毛雨",
    56: "冻毛毛雨",
    57: "强冻毛毛雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "雪粒",
    80: "小阵雨",
    81: "阵雨",
    82: "强阵雨",
    85: "小阵雪",
    86: "强阵雪",
    95: "雷暴",
    96: "雷暴伴小冰雹",
    99: "雷暴伴大冰雹",
}


def weather_label(code: int) -> str:
    return _WEATHER_LABELS.get(int(code), f"未知天气码 {code}")


class OpenMeteoWeather:
    """Open-Meteo daily forecast (no API key, free for non-commercial use)."""

    BASE_URL = "https://api.open-meteo.com/v1/forecast"

    def __init__(
        self,
        *,
        store: SnapshotStore | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 20.0,
    ) -> None:
        self.store = store
        self.transport = transport
        self.timeout_s = timeout_s

    def forecast(self, district: str, checkin: str, checkout: str) -> dict[str, Any]:
        if district not in SHENZHEN_COORDS:
            supported = "、".join(SHENZHEN_COORDS)
            raise SourceError(f"unsupported district: {district}; supported: {supported}")
        start = date.fromisoformat(checkin)
        end = date.fromisoformat(checkout)
        if end <= start:
            raise SourceError("checkout must be after checkin")
        args = {"district": district, "checkin": checkin, "checkout": checkout}
        key = snapshot_key("open-meteo", "forecast", args)
        return record_or_replay(
            self.store,
            key,
            lambda: self._fetch(district, start, end - timedelta(days=1), args),
        )

    def _fetch(
        self,
        district: str,
        start: date,
        end_inclusive: date,
        args: dict[str, str],
    ) -> dict[str, Any]:
        lat, lon = coords_for(district)
        payload = fetch_json(
            self.BASE_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum",
                "timezone": "Asia/Shanghai",
                "start_date": start.isoformat(),
                "end_date": end_inclusive.isoformat(),
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        daily = payload.get("daily")
        if not isinstance(daily, dict):
            raise SourceError("open-meteo response missing daily block")
        times = daily.get("time") or []
        codes = daily.get("weather_code") or []
        t_max = daily.get("temperature_2m_max") or []
        t_min = daily.get("temperature_2m_min") or []
        precip = daily.get("precipitation_sum") or []
        days: list[dict[str, Any]] = []
        for index, day in enumerate(times):
            code = int(codes[index]) if index < len(codes) and codes[index] is not None else -1
            days.append({
                "date": day,
                "condition": weather_label(code),
                "weather_code": code,
                "temp_min_c": t_min[index] if index < len(t_min) else None,
                "temp_max_c": t_max[index] if index < len(t_max) else None,
                "precip_mm": precip[index] if index < len(precip) else None,
            })
        if not days:
            raise SourceError("open-meteo returned no daily data")
        return {
            "district": district,
            "checkin": args["checkin"],
            "checkout": args["checkout"],
            "days": days,
            "source": "open-meteo",
            "fetched_at": utc_now(),
        }
