from __future__ import annotations

from typing import Any
from urllib.parse import quote
from uuid import uuid4

from ..sources.base import utc_now
from .models import CardHotel, DecisionCard, HotelOffer, TripBrief, WebResult
from .scoring import ScoredOffer

DISCLAIMER = (
    "价格与库存以预订页为准；通过本页链接预订，我们可能获得佣金，不影响你的价格。"
)

HOTEL_SOURCE_TITLES = {"serpapi-google-hotels": "SerpApi Google Hotels"}

ContextBlocks = dict[str, dict[str, Any]]


class NoCandidatesError(ValueError):
    """The decision card cannot be built without usable ranked candidates."""


def _context_blocks(
    context: dict[str, dict[str, Any] | None] | None,
) -> ContextBlocks:
    blocks: ContextBlocks = {}
    for key, block in (context or {}).items():
        if not isinstance(block, dict):
            continue
        if not block.get("summary"):
            continue
        blocks[key] = block
    return blocks


def build_context_block(
    context: dict[str, dict[str, Any] | None] | None,
) -> dict[str, dict[str, Any]]:
    """Normalize context blocks for rendering: summary plus source metadata."""
    blocks: dict[str, dict[str, Any]] = {}
    for key, block in _context_blocks(context).items():
        blocks[key] = {
            "summary": str(block["summary"]),
            "source_id": f"src_{key}",
            "source": str(block.get("source") or ""),
            "fetched_at": str(block.get("fetched_at") or ""),
        }
    return blocks


def _hotel_source(offers: list[HotelOffer]) -> dict[str, Any]:
    source = offers[0].source if offers else ""
    return {
        "id": "src_hotel",
        "kind": "hotel",
        "title": HOTEL_SOURCE_TITLES.get(source, source),
        "url": next((offer.link for offer in offers if offer.link), ""),
        "fetched_at": max(
            (offer.fetched_at for offer in offers if offer.fetched_at),
            default="",
        ),
    }


def build_source_list(
    offers: list[HotelOffer],
    web_results: list[WebResult],
    context: dict[str, dict[str, Any] | None] | None,
) -> list[dict]:
    sources: list[dict] = [_hotel_source(offers)]
    for page in web_results:
        sources.append({
            "id": page.id,
            "kind": "web",
            "title": page.title,
            "url": page.url,
            "fetched_at": page.fetched_at,
        })
    for key, block in _context_blocks(context).items():
        sources.append({
            "id": f"src_{key}",
            "kind": key,
            "title": str(block.get("source") or key),
            "url": "",
            "fetched_at": str(block.get("fetched_at") or ""),
        })
    return sources


def build_hotel_reasons(item: ScoredOffer, brief: TripBrief) -> list[str]:
    """Matched structured preferences first, then budget, distance, rating.

    ``安静``/``近地铁``/``位置优先`` have no provider field yet and are
    deferred. The fallback text never claims an unverified dimension.
    """
    offer = item.offer
    preferences = brief.preferences
    reasons: list[str] = []
    if "含早" in preferences and offer.breakfast is True:
        reasons.append("含早餐，出行更省心")
    if "可取消" in preferences and offer.cancelable is True:
        reasons.append("可免费取消，行程更灵活")
    if "高评分" in preferences and offer.rating >= 4.5:
        reasons.append(f"评分 {offer.rating:.1f}，达到高评分偏好")
    if offer.price_cny <= brief.budget_per_night:
        reasons.append(f"每晚约 ¥{offer.price_cny:.0f}，在预算内")
    if item.distance_km is not None:
        reasons.append(f"距{item.anchor}约 {item.distance_km:.1f} km")
    if offer.rating >= 4.5 and "高评分" not in preferences:
        reasons.append(f"评分 {offer.rating:.1f}，口碑较好")
    if not reasons:
        reasons.append("符合本次简报的基本筛选条件")
    return reasons[:3]


def build_hotel_tradeoffs(item: ScoredOffer, brief: TripBrief) -> list[str]:
    offer = item.offer
    items: list[str] = []
    if offer.price_cny > brief.budget_per_night:
        items.append(f"每晚比预算高 ¥{offer.price_cny - brief.budget_per_night:.0f}")
    if item.distance_km is not None and item.distance_km > 5.0:
        items.append(f"距{item.anchor}约 {item.distance_km:.1f} km，略远")
    if offer.rating < 4.0:
        items.append(f"评分 {offer.rating:.1f}，低于 4.0")
    if "含早" in brief.preferences and offer.breakfast is None:
        items.append("早餐信息未确认")
    if "可取消" in brief.preferences and offer.cancelable is None:
        items.append("取消政策未确认")
    if offer.price_status != "live":
        items.append("价格不是实时价，以预订页为准")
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
        reasons=build_hotel_reasons(item, brief),
        tradeoffs=build_hotel_tradeoffs(item, brief),
        evidence_ids=["src_hotel"],
        booking_url=f"/go/{card_id}/{quote(offer.hotel_id, safe='')}",
    )


def _why_not(
    item: ScoredOffer, top: list[ScoredOffer], brief: TripBrief
) -> dict[str, str]:
    offer = item.offer
    top_distances = [
        entry.distance_km for entry in top if entry.distance_km is not None
    ]
    nearest_top = min(top_distances) if top_distances else None
    min_top_rating = min((entry.offer.rating for entry in top), default=0.0)
    if offer.price_cny > brief.budget_per_night:
        reason = f"每晚比预算高 ¥{offer.price_cny - brief.budget_per_night:.0f}"
    elif (
        item.distance_km is not None
        and nearest_top is not None
        and item.distance_km > nearest_top + 1.0
    ):
        reason = (
            f"距{item.anchor}约 {item.distance_km:.1f} km，"
            f"比首选远 {item.distance_km - nearest_top:.1f} km"
        )
    elif offer.rating < min_top_rating:
        reason = f"评分 {offer.rating:.1f}，低于已选酒店"
    else:
        reason = (
            f"综合匹配分 {item.score:.2f}，"
            f"低于第 {len(top)} 名 {top[-1].score:.2f}"
        )
    return {"name": offer.name, "reason": reason}


def template_card(
    brief: TripBrief,
    ranked: list[ScoredOffer],
    context: dict[str, dict[str, Any] | None] | None,
    web_results: list[WebResult],
    *,
    model: str,
    cost_cny: float,
    max_hotels: int = 3,
) -> DecisionCard:
    if not ranked or max_hotels < 1:
        raise NoCandidatesError(
            "template_card requires ranked candidates and max_hotels >= 1"
        )
    card_id = f"card_{uuid4().hex[:12]}"
    share_id = f"s_{uuid4().hex[:10]}"
    top = ranked[:max_hotels]
    hotels = [_card_hotel(item, brief, card_id) for item in top]
    why_not = [
        _why_not(item, top, brief)
        for item in ranked[max_hotels : max_hotels + 2]
    ]
    budget_pick = min(
        top, key=lambda item: (item.offer.price_cny, item.offer.hotel_id)
    )
    location_candidates = [item for item in top if item.distance_km is not None]
    location_pick = (
        min(
            location_candidates,
            key=lambda item: (item.distance_km, item.offer.hotel_id),
        )
        if location_candidates
        else None
    )
    if len(top) == 1:
        summary = f"本次只有{budget_pick.offer.name}符合条件"
        location_pick_id = (
            budget_pick.offer.hotel_id if budget_pick.distance_km is not None else None
        )
    elif location_pick is None:
        summary = f"预算优先选{budget_pick.offer.name}；位置数据暂缺"
        location_pick_id = None
    elif location_pick.offer.hotel_id == budget_pick.offer.hotel_id:
        summary = f"预算和位置都优先选{budget_pick.offer.name}"
        location_pick_id = budget_pick.offer.hotel_id
    else:
        summary = (
            f"预算优先选{budget_pick.offer.name}，"
            f"位置优先选{location_pick.offer.name}"
        )
        location_pick_id = location_pick.offer.hotel_id
    context_block = build_context_block(context)
    return DecisionCard(
        card_id=card_id,
        share_id=share_id,
        brief=brief,
        hotels=hotels,
        why_not=why_not,
        context=context_block,
        recommendation={
            "budget_pick": budget_pick.offer.hotel_id,
            "location_pick": location_pick_id,
            "summary": summary,
        },
        sources=build_source_list(
            [item.offer for item in top], web_results, context
        ),
        disclaimer=DISCLAIMER,
        generated_at=utc_now(),
        model=model,
        cost_cny=cost_cny,
    )
