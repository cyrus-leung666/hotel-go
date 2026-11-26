from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

from .cities import get_city
from .models import HotelOffer, TripBrief

WEIGHTS = {"budget": 0.35, "location": 0.30, "quality": 0.35}

_WEIGHT_TOLERANCE = 1e-6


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
    """Blend rating, review confidence and matched structured preferences.

    Only ``含早``/``可取消``/``高评分`` have matching provider fields today.
    ``安静``/``近地铁``/``位置优先`` are deferred rather than guessed.
    """
    rating_norm = offer.rating / 5.0 if offer.rating > 0 else 0.5
    confidence = min(1.0, math.log1p(offer.review_count) / math.log1p(1000))
    base = 0.75 * rating_norm + 0.25 * confidence
    checks: list[float] = []
    if "含早" in preferences:
        if offer.breakfast is None:
            checks.append(0.5)
        else:
            checks.append(1.0 if offer.breakfast else 0.0)
    if "可取消" in preferences:
        if offer.cancelable is None:
            checks.append(0.5)
        else:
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
    a = min(1.0, max(0.0, a))
    return round(2 * radius * math.asin(math.sqrt(a)), 2)


def _resolve_weights(weights: Mapping[str, float] | None) -> dict[str, float]:
    resolved = dict(WEIGHTS)
    if weights is None:
        return resolved
    unknown = set(weights) - set(WEIGHTS)
    if unknown:
        raise ValueError(
            f"unknown weight keys: {sorted(unknown)}; allowed: {sorted(WEIGHTS)}"
        )
    resolved.update(weights)
    total = sum(resolved.values())
    if abs(total - 1.0) > _WEIGHT_TOLERANCE:
        raise ValueError(f"weights must sum to 1.0, got {total:.6f}")
    return resolved


def _dedupe_offers(offers: list[HotelOffer]) -> list[HotelOffer]:
    """Keep the cheapest offer per hotel_id; ties broken deterministically."""
    ordered = sorted(
        offers,
        key=lambda offer: (
            offer.hotel_id,
            offer.price_cny,
            -offer.rating,
            -offer.review_count,
            -int(bool(offer.breakfast)),
            -int(bool(offer.cancelable)),
            offer.fetched_at,
            offer.source,
        ),
    )
    unique: list[HotelOffer] = []
    seen: set[str] = set()
    for offer in ordered:
        if offer.hotel_id in seen:
            continue
        seen.add(offer.hotel_id)
        unique.append(offer)
    return unique


def rank_offers(
    offers: list[HotelOffer],
    brief: TripBrief,
    *,
    weights: Mapping[str, float] | None = None,
) -> list[ScoredOffer]:
    resolved_weights = _resolve_weights(weights)
    city = get_city(brief.city)
    anchor = f"{city.name}市中心"
    ranked: list[ScoredOffer] = []
    for offer in _dedupe_offers(offers):
        distance = None
        if offer.lat is not None and offer.lon is not None:
            distance = haversine_km(
                offer.lat, offer.lon, city.center[0], city.center[1]
            )
        score = (
            resolved_weights["budget"]
            * budget_score(offer.price_cny, brief.budget_per_night)
            + resolved_weights["location"] * location_score(distance)
            + resolved_weights["quality"] * quality_score(offer, brief.preferences)
        )
        ranked.append(
            ScoredOffer(
                offer=offer,
                score=round(score, 4),
                distance_km=distance,
                anchor=anchor,
            )
        )
    ranked.sort(
        key=lambda item: (
            -item.score,
            item.offer.price_cny,
            item.offer.hotel_id,
        )
    )
    return ranked
