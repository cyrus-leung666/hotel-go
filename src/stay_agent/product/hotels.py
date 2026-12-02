from __future__ import annotations

import hashlib
import re
from typing import Any, Protocol

import httpx

from ..sources.base import (
    ConfigurationError,
    SnapshotStore,
    SourceError,
    fetch_json,
    utc_now,
)
from .adapters.base import CachedAdapter, Freshness
from .cache import ProviderCache
from .models import HotelOffer
from .quota import QuotaLedger

NO_RESULTS_MARKERS = (
    "hasn't returned any results",
    "has not returned any results",
)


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


def _area(value: Any) -> str:
    if isinstance(value, (list, tuple)):
        return "、".join(str(item).strip() for item in value if str(item).strip())
    if value is None:
        return ""
    return str(value)


class SerpApiGoogleHotels(CachedAdapter):
    """City-level Google Hotels search via SerpApi (cached for 6 hours)."""

    provider_name = "serpapi-google-hotels"
    snapshot_source = "serpapi-google-hotels-product"
    operations = ("search",)
    cache_ttl_s = 6 * 3600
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
        timeout_s: float = 25.0,
        retries: int = 1,
    ) -> None:
        super().__init__(
            store=store, cache=cache, quota=quota, cache_mode=cache_mode
        )
        self.api_key = api_key
        self.transport = transport
        self.timeout_s = timeout_s
        self.retries = retries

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
        return self._cached(
            "search",
            args,
            lambda: self._fetch(city, checkin, checkout, adults),
            lambda payload, freshness: self._parse(payload, limit, freshness),
        )

    def _fetch(
        self, city: str, checkin: str, checkout: str, adults: int
    ) -> dict[str, Any]:
        if not self.api_key:
            raise ConfigurationError("SERPAPI_API_KEY is not configured")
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
            retries=self.retries,
        )
        error = payload.get("error")
        if error:
            message = str(error).lower()
            if any(marker in message for marker in NO_RESULTS_MARKERS):
                return {"properties": [], "_stay_fetched_at": utc_now()}
            raise SourceError(f"serpapi google_hotels error: {error}")
        properties = payload.get("properties")
        if properties is not None and not isinstance(properties, list):
            # Validate before caching so one malformed response cannot become
            # a sticky failure for the whole TTL window.
            raise SourceError(
                "unexpected serpapi google_hotels response: properties is not a list"
            )
        return {**payload, "_stay_fetched_at": utc_now()}

    def _parse(
        self,
        payload: dict[str, Any],
        limit: int,
        freshness: Freshness = Freshness.LIVE,
    ) -> list[HotelOffer]:
        properties = payload.get("properties")
        if properties is None:
            return []
        if not isinstance(properties, list):
            raise SourceError(
                "unexpected serpapi google_hotels response: properties is not a list"
            )
        fetched_at = payload.get("_stay_fetched_at") or utc_now()
        offers = [
            offer
            for item in properties
            if isinstance(item, dict)
            and (offer := self._to_offer(item, freshness, fetched_at)) is not None
        ]
        offers.sort(key=lambda offer: offer.price_cny)
        return offers[:limit]

    def _to_offer(
        self,
        item: dict[str, Any],
        freshness: Freshness = Freshness.LIVE,
        fetched_at: str | None = None,
    ) -> HotelOffer | None:
        rate = item.get("rate_per_night")
        if not isinstance(rate, dict):
            return None
        price = _number(rate.get("extracted_lowest") or rate.get("lowest"))
        if price is None or price <= 0:
            return None

        name = str(item.get("name") or "")
        link = str(item.get("link") or "")
        token = str(item.get("property_token") or "")
        if token:
            hotel_id = token
        elif name or link:
            digest = hashlib.sha1(f"{name}|{link}".encode("utf-8")).hexdigest()[:12]
            hotel_id = f"hotel-{digest}"
        else:
            return None

        coords = item.get("gps_coordinates")
        if not isinstance(coords, dict):
            coords = {}
        lat = _number(coords.get("latitude"))
        lon = _number(coords.get("longitude"))

        raw_amenities = item.get("amenities")
        amenities = (
            [str(amenity) for amenity in raw_amenities]
            if isinstance(raw_amenities, list)
            else []
        )
        breakfast = None
        if amenities:
            breakfast = any(
                "早餐" in amenity or "breakfast" in amenity.lower()
                for amenity in amenities
            )

        rating = max(0.0, min(_number(item.get("overall_rating")) or 0.0, 5.0))
        review_count = max(0, int(_number(item.get("reviews")) or 0))
        return HotelOffer(
            hotel_id=hotel_id,
            name=name or "未命名酒店",
            area=_area(item.get("neighborhood")),
            rating=rating,
            review_count=review_count,
            price_cny=round(price, 2),
            price_status=freshness.value,
            fetched_at=fetched_at or utc_now(),
            source="serpapi-google-hotels",
            link=link,
            address=str(item.get("address") or ""),
            lat=lat,
            lon=lon,
            breakfast=breakfast,
        )
