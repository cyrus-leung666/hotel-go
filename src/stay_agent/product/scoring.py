from __future__ import annotations

import math
from dataclasses import dataclass

from .cities import get_city
from .models import HotelOffer, TripBrief

WEIGHTS = {"budget": 0.35, "location": 0.30, "quality": 0.35}


@dataclass
class ScoredOffer:
    offer: HotelOffer
    score: float
    distance_km: float | None
    anchor: str


def budget_score(price_cny: float, budget: float) -> float:
    """1.0 inside budget; linearly to 0 at 1.5x budget."""
    if budget <= 0:
        return 0.0
    if price_cny <= budget:
        return 1.0
    over_ratio = (price_cny - budget) / (budget * 0.5)
    return max(0.0, min(1.0, 1.0 - over_ratio))


def location_score(distance_km: float | None) -> float:
    if distance_km is None:
        return 0.5
    return max(0.0, min(1.0, 1.0 - distance_km / 10.0))


def quality_score(offer: HotelOffer, preferences: list[str]) -> float:
    base = min(max(offer.rating, 0.0), 5.0) / 5.0
    checks: list[float] = []
    if "含早" in preferences:
        checks.append(1.0 if offer.breakfast else 0.0)
    if "可取消" in preferences:
        checks.append(1.0 if offer.cancelable else 0.0)
    if "高评分" in preferences:
        checks.append(1.0 if offer.rating >= 4.5 else 0.0)
    preference_part = sum(checks) / len(checks) if checks else 0.5
    return 0.7 * base + 0.3 * preference_part


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    radius = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = phi2 - phi1
    d_lambda = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return round(2 * radius * math.asin(math.sqrt(a)), 2)


def rank_offers(offers: list[HotelOffer], brief: TripBrief) -> list[ScoredOffer]:
    city = get_city(brief.city)
    anchor = f"{city.name}市中心"
    ranked: list[ScoredOffer] = []
    for offer in offers:
        distance = None
        if offer.lat is not None and offer.lon is not None:
            distance = haversine_km(
                offer.lat, offer.lon, city.center[0], city.center[1]
            )
        score = (
            WEIGHTS["budget"] * budget_score(offer.price_cny, brief.budget_per_night)
            + WEIGHTS["location"] * location_score(distance)
            + WEIGHTS["quality"] * quality_score(offer, brief.preferences)
        )
        ranked.append(
            ScoredOffer(
                offer=offer,
                score=round(score, 4),
                distance_km=distance,
                anchor=anchor,
            )
        )
    ranked.sort(key=lambda item: (-item.score, item.offer.price_cny))
    return ranked
