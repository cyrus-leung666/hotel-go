from __future__ import annotations

import re
from typing import Any, Protocol

import httpx

from ..sources.base import (
    SnapshotStore,
    SourceError,
    fetch_json,
    record_or_replay,
    snapshot_key,
    utc_now,
)
from .models import HotelOffer


class HotelPriceProvider(Protocol):
    def search(
        self, city: str, checkin: str, checkout: str, *, adults: int = 2, limit: int = 20
    ) -> list[HotelOffer]: ...


def _number(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        match = re.search(r"\d+(?:\.\d+)?", value.replace(",", ""))
        if match:
            return float(match.group())
    return None


class SerpApiGoogleHotels:
    """City-level Google Hotels search via SerpApi."""

    BASE_URL = "https://serpapi.com/search.json"

    def __init__(
        self,
        api_key: str,
        *,
        store: SnapshotStore | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 25.0,
    ) -> None:
        self.api_key = api_key
        self.store = store
        self.transport = transport
        self.timeout_s = timeout_s

    def search(
        self,
        city: str,
        checkin: str,
        checkout: str,
        *,
        adults: int = 2,
        limit: int = 20,
    ) -> list[HotelOffer]:
        args = {
            "city": city,
            "checkin": checkin,
            "checkout": checkout,
            "adults": adults,
            "limit": limit,
        }
        key = snapshot_key("serpapi-google-hotels-product", "search", args)
        payload = record_or_replay(
            self.store, key, lambda: self._fetch(city, checkin, checkout, adults)
        )
        offers = [
            offer
            for item in payload.get("properties") or []
            if (offer := self._to_offer(item)) is not None
        ]
        offers.sort(key=lambda offer: offer.price_cny)
        return offers[:limit]

    def _fetch(
        self, city: str, checkin: str, checkout: str, adults: int
    ) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("SERPAPI_API_KEY is not configured")
        payload = fetch_json(
            self.BASE_URL,
            params={
                "engine": "google_hotels",
                "q": f"{city} 酒店",
                "check_in_date": checkin,
                "check_out_date": checkout,
                "currency": "CNY",
                "gl": "cn",
                "hl": "zh-cn",
                "adults": adults,
                "api_key": self.api_key,
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
        )
        if payload.get("error"):
            raise SourceError(f"serpapi google_hotels error: {payload['error']}")
        return payload

    def _to_offer(self, item: dict[str, Any]) -> HotelOffer | None:
        rate = item.get("rate_per_night") or {}
        price = _number(rate.get("extracted_lowest") or rate.get("lowest"))
        if price is None or price <= 0:
            return None
        coords = item.get("gps_coordinates") or {}
        lat = _number(coords.get("latitude"))
        lon = _number(coords.get("longitude"))
        amenities = [str(amenity) for amenity in item.get("amenities") or []]
        breakfast = None
        if amenities:
            breakfast = any(
                "早餐" in amenity or "breakfast" in amenity.lower()
                for amenity in amenities
            )
        rating = _number(item.get("overall_rating")) or 0.0
        return HotelOffer(
            hotel_id=str(item.get("property_token") or item.get("name") or ""),
            name=str(item.get("name") or "未命名酒店"),
            area=str(item.get("neighborhood") or ""),
            rating=min(rating, 5.0),
            review_count=int(_number(item.get("reviews")) or 0),
            price_cny=round(price, 2),
            fetched_at=utc_now(),
            source="serpapi-google-hotels",
            link=str(item.get("link") or ""),
            address=str(item.get("address") or ""),
            lat=lat,
            lon=lon,
            breakfast=breakfast,
        )
