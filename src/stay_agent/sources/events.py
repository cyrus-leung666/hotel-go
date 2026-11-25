from __future__ import annotations

import hashlib
from datetime import datetime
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


_CATEGORY_QUERIES = {
    "展览": "exhibitions",
    "展会": "exhibitions",
    "展": "exhibitions",
    "演唱会": "concerts",
    "音乐会": "concerts",
    "演出": "concerts",
}

_SHENZHEN_DISTRICTS = (
    "南山区",
    "福田区",
    "罗湖区",
    "宝安区",
    "龙岗区",
    "盐田区",
    "龙华区",
    "坪山区",
    "光明区",
    "大鹏新区",
)


def _stable_id(*parts: str) -> str:
    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()
    return f"evt-{digest[:12]}"


def _query_for(category: str | None) -> str:
    """Google Events indexes English city-level queries for Shenzhen.

    District names and Chinese keywords return zero results in practice, so the
    query is deliberately city-level; district is detected from the venue
    address afterwards.
    """
    topic = _CATEGORY_QUERIES.get((category or "").strip())
    return f"Shenzhen {topic or 'events'}"


def _is_no_results(message: str) -> bool:
    lowered = message.lower()
    return (
        "hasn't returned any results" in lowered
        or "has not returned any results" in lowered
    )


def _detect_district(text: str) -> str:
    for name in _SHENZHEN_DISTRICTS:
        if name in text:
            return name
    return "深圳市"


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


class SerpApiEvents:
    """Google Events via SerpApi. Shares the 250/month free search quota."""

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

    def search(
        self,
        district: str,
        start: str,
        end: str,
        category: str | None = None,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("SERPAPI_API_KEY is not configured")
        args = {
            "district": district,
            "start": start,
            "end": end,
            "category": category or "",
        }
        key = snapshot_key("serpapi-google-events", "search", args)
        return record_or_replay(
            self.store, key, lambda: self._fetch(district, start, end, category)
        )

    def _fetch(
        self,
        district: str,
        start: str,
        end: str,
        category: str | None,
    ) -> dict[str, Any]:
        payload = fetch_json(
            self.BASE_URL,
            params={
                "engine": "google_events",
                "q": _query_for(category),
                "location": "Shenzhen, Guangdong, China",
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
        items = payload.get("events_results") or []
        default_year = int(start[:4])
        events = [self._to_event(item, category, default_year) for item in items]
        window_events = [
            event
            for event in events
            if event["start"] and event["start"] < end and event["end"] >= start
        ]
        return {
            "district": district,
            "start": start,
            "end": end,
            "category": category,
            "scope": "city",
            "count": len(window_events),
            "events": window_events,
            "source": "serpapi-google-events",
            "fetched_at": utc_now(),
            "note": (
                "Google Events covers Shenzhen at city level and indexes English queries; "
                "district is detected from the venue address and may be 深圳市. "
                "Dates are parsed from display strings; verify with the venue."
            ),
        }

    def _to_event(
        self,
        item: dict[str, Any],
        category: str | None,
        default_year: int,
    ) -> dict[str, Any]:
        date_info = item.get("date") or {}
        start_text = str(date_info.get("start_date") or "")
        start_date = _parse_event_date(start_text, default_year)
        venue = item.get("venue") or {}
        address = item.get("address") or []
        title = str(item.get("title") or "")
        venue_name = str(venue.get("name") or (address[0] if address else ""))
        address_text = " ".join(str(part) for part in address)
        district = _detect_district(f"{venue_name} {address_text}")
        return {
            "id": _stable_id(title, start_text, venue_name),
            "title": title,
            "district": district,
            "venue": venue_name,
            "start": start_date,
            "end": start_date,
            "date_text": str(date_info.get("when") or start_text),
            "category": category or "活动",
            "link": str(item.get("link") or ""),
            "description": str(item.get("description") or ""),
            "source": "serpapi-google-events",
        }
