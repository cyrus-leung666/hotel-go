from __future__ import annotations

import re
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


def _parse_number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
        if match:
            return float(match.group())
    return None


def _stable_id(name: str, link: str) -> str:
    import hashlib

    digest = hashlib.sha1(f"{name}|{link}".encode("utf-8")).hexdigest()
    return f"gh-{digest[:12]}"


class SerpApiHotels:
    """Google Hotels via SerpApi (250 free searches/month, shared with events)."""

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
        checkin: str,
        checkout: str,
        max_price: float | None = None,
        min_rating: float | None = None,
        brand: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("SERPAPI_API_KEY is not configured")
        args = {
            "district": district,
            "checkin": checkin,
            "checkout": checkout,
            "max_price": max_price,
            "min_rating": min_rating,
            "brand": brand or "",
            "limit": limit,
        }
        key = snapshot_key("serpapi-google-hotels", "search", args)
        return record_or_replay(
            self.store,
            key,
            lambda: self._fetch(
                district, checkin, checkout, max_price, min_rating, brand, limit
            ),
        )

    def _fetch(
        self,
        district: str,
        checkin: str,
        checkout: str,
        max_price: float | None,
        min_rating: float | None,
        brand: str | None,
        limit: int,
    ) -> dict[str, Any]:
        payload = fetch_json(
            self.BASE_URL,
            params={
                "engine": "google_hotels",
                "q": f"{district} 深圳 酒店",
                "check_in_date": checkin,
                "check_out_date": checkout,
                "currency": "CNY",
                "gl": "cn",
                "hl": "zh-cn",
                "adults": 2,
                "api_key": self.api_key,
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        if payload.get("error"):
            raise SourceError(f"serpapi google_hotels error: {payload['error']}")
        offers = [
            offer
            for item in payload.get("properties") or []
            if (offer := self._to_offer(item, district, checkin, checkout)) is not None
        ]
        if max_price is not None:
            offers = [offer for offer in offers if offer["price"] <= float(max_price)]
        if min_rating is not None:
            offers = [offer for offer in offers if offer["rating"] >= float(min_rating)]
        if brand:
            offers = [
                offer
                for offer in offers
                if brand in offer["brand"] or brand in offer["name"]
            ]
        offers.sort(key=lambda offer: offer["price"])
        return {
            "district": district,
            "checkin": checkin,
            "checkout": checkout,
            "count": len(offers),
            "offers": offers[: max(1, limit)],
            "source": "serpapi-google-hotels",
            "fetched_at": utc_now(),
            "note": "Google Hotels prices are nightly minimums in CNY; room-level details may differ.",
        }

    def _to_offer(
        self,
        item: dict[str, Any],
        district: str,
        checkin: str,
        checkout: str,
    ) -> dict[str, Any] | None:
        rate = item.get("rate_per_night") or {}
        price = _parse_number(rate.get("extracted_lowest") or rate.get("lowest"))
        if price is None:
            return None
        name = str(item.get("name") or "未命名酒店")
        link = str(item.get("link") or "")
        rating = _parse_number(item.get("overall_rating"))
        if rating is None:
            rating = _parse_number(item.get("hotel_class"))
        return {
            "id": str(item.get("property_token") or _stable_id(name, link)),
            "name": name,
            "district": district,
            "brand": str(item.get("hotel_class") or ""),
            "rating": rating or 0.0,
            "room_type": "最低价房型",
            "breakfast": None,
            "cancelable": None,
            "price": round(price, 2),
            "link": link,
        }

    def find(self, name: str, district: str | None = None) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("SERPAPI_API_KEY is not configured")
        args = {"name": name, "district": district or ""}
        key = snapshot_key("serpapi-google-hotels", "find", args)
        return record_or_replay(self.store, key, lambda: self._fetch_find(name, district))

    def _fetch_find(self, name: str, district: str | None) -> dict[str, Any]:
        query = f"{name} 深圳" + (f" {district}" if district else "")
        payload = fetch_json(
            self.BASE_URL,
            params={
                "engine": "google_hotels",
                "q": query,
                "currency": "CNY",
                "gl": "cn",
                "hl": "zh-cn",
                "api_key": self.api_key,
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        if payload.get("error"):
            raise SourceError(f"serpapi google_hotels error: {payload['error']}")
        hotels = []
        for item in payload.get("properties") or []:
            hotel_name = str(item.get("name") or "")
            if name not in hotel_name:
                continue
            link = str(item.get("link") or "")
            hotels.append({
                "id": str(item.get("property_token") or _stable_id(hotel_name, link)),
                "name": hotel_name,
                "district": district or "",
                "brand": str(item.get("hotel_class") or ""),
                "rating": _parse_number(item.get("overall_rating")) or 0.0,
                "address": str(item.get("address") or ""),
                "link": link,
            })
        return {
            "query": name,
            "district": district,
            "count": len(hotels),
            "hotels": hotels,
            "source": "serpapi-google-hotels",
            "fetched_at": utc_now(),
        }

    def room_types(self, hotel_id: str, checkin: str, checkout: str) -> dict[str, Any]:
        raise SourceError(
            "live room-level rates are not implemented in the SerpApi adapter; "
            "use search_hotels for the nightly minimum"
        )

    def price_history(
        self, hotel_id: str, room_type: str, days: int, end_date: str | None
    ) -> dict[str, Any]:
        raise SourceError(
            "live price history is not exposed by SerpApi; build history from recorded snapshots"
        )

    def compare(
        self, hotel_ids: list[str], checkin: str, checkout: str
    ) -> dict[str, Any]:
        raise SourceError(
            "live compare_prices is not implemented; call search_hotels for each hotel"
        )
