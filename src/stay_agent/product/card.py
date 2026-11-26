from __future__ import annotations

from uuid import uuid4

from ..sources.base import utc_now
from .models import CardHotel, DecisionCard, HotelOffer, TripBrief, WebResult
from .scoring import ScoredOffer

DISCLAIMER = (
    "价格与库存以预订页为准；通过本页链接预订，我们可能获得佣金，不影响你的价格。"
)


def build_source_list(
    offers: list[HotelOffer],
    web_results: list[WebResult],
    context: dict[str, dict],
) -> list[dict]:
    sources: list[dict] = [
        {
            "id": "src_hotel",
            "kind": "hotel",
            "title": "SerpApi Google Hotels",
            "url": "",
            "fetched_at": offers[0].fetched_at if offers else "",
        }
    ]
    for page in web_results:
        sources.append({
            "id": page.id,
            "kind": "web",
            "title": page.title,
            "url": page.url,
            "fetched_at": page.fetched_at,
        })
    for key in ("weather", "traffic", "events"):
        block = context.get(key) or {}
        if not block.get("summary"):
            continue
        sources.append({
            "id": f"src_{key}",
            "kind": key,
            "title": str(block.get("source") or key),
            "url": "",
            "fetched_at": str(block.get("fetched_at") or ""),
        })
    return sources


def _reasons(item: ScoredOffer, brief: TripBrief) -> list[str]:
    offer = item.offer
    reasons: list[str] = []
    if offer.price_cny <= brief.budget_per_night:
        reasons.append(f"每晚约 ¥{offer.price_cny:.0f}，在预算内")
    if item.distance_km is not None:
        reasons.append(f"距{item.anchor}约 {item.distance_km:.1f} km")
    if offer.rating >= 4.5:
        reasons.append(f"评分 {offer.rating:.1f}，口碑较好")
    if offer.breakfast and "含早" in brief.preferences:
        reasons.append("含早餐，适合带家人")
    if not reasons:
        reasons.append("价格、评分与位置符合本次筛选条件")
    return reasons[:3]


def _tradeoffs(item: ScoredOffer, brief: TripBrief) -> list[str]:
    offer = item.offer
    items: list[str] = []
    if offer.price_cny > brief.budget_per_night:
        items.append(f"每晚比预算高 ¥{offer.price_cny - brief.budget_per_night:.0f}")
    if 0 < offer.review_count < 200:
        items.append("评价样本较少")
    if offer.cancelable is False:
        items.append("不可取消")
    return items[:2]


def _card_hotel(item: ScoredOffer, brief: TripBrief, card_id: str) -> CardHotel:
    offer = item.offer
    return CardHotel(
        hotel_id=offer.hotel_id,
        name=offer.name,
        area=offer.area,
        rating=offer.rating,
        review_count=offer.review_count,
        price_cny=offer.price_cny,
        price_status=offer.price_status,
        fetched_at=offer.fetched_at,
        price_source=offer.source,
        distance_to_anchor_km=item.distance_km,
        anchor=item.anchor,
        breakfast=offer.breakfast,
        cancelable=offer.cancelable,
        reasons=_reasons(item, brief),
        tradeoffs=_tradeoffs(item, brief),
        evidence_ids=["src_hotel"],
        booking_url=f"/go/{card_id}/{offer.hotel_id}",
    )


def template_card(
    brief: TripBrief,
    ranked: list[ScoredOffer],
    context: dict[str, dict],
    web_results: list[WebResult],
    *,
    model: str,
    cost_cny: float,
    max_hotels: int = 3,
) -> DecisionCard:
    card_id = f"card_{uuid4().hex[:12]}"
    share_id = f"s_{uuid4().hex[:10]}"
    top = ranked[:max_hotels]
    hotels = [_card_hotel(item, brief, card_id) for item in top]
    why_not = [
        {
            "name": item.offer.name,
            "reason": "价格、距离或评分与本次简报不匹配",
        }
        for item in ranked[max_hotels : max_hotels + 2]
    ]
    budget_pick = min(top, key=lambda item: item.offer.price_cny)
    location_candidates = [item for item in top if item.distance_km is not None]
    location_pick = (
        min(location_candidates, key=lambda item: item.distance_km)
        if location_candidates
        else top[0]
    )
    context_block = {
        key: {
            "summary": block["summary"],
            "source_id": f"src_{key}",
            "source": block.get("source", ""),
            "fetched_at": block.get("fetched_at", ""),
        }
        for key, block in context.items()
        if block.get("summary")
    }
    return DecisionCard(
        card_id=card_id,
        share_id=share_id,
        brief=brief,
        hotels=hotels,
        why_not=why_not,
        context=context_block,
        recommendation={
            "budget_pick": budget_pick.offer.hotel_id,
            "location_pick": location_pick.offer.hotel_id,
            "summary": (
                f"预算优先选{budget_pick.offer.name}，"
                f"位置优先选{location_pick.offer.name}"
            ),
        },
        sources=build_source_list([item.offer for item in top], web_results, context),
        disclaimer=DISCLAIMER,
        generated_at=utc_now(),
        model=model,
        cost_cny=cost_cny,
    )
