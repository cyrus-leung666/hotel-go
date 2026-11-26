from datetime import date

import pytest

from stay_agent.product.card import (
    NoCandidatesError,
    build_hotel_reasons,
    build_hotel_tradeoffs,
    template_card,
)
from stay_agent.product.models import HotelOffer, TripBrief
from stay_agent.product.scoring import (
    budget_score,
    location_score,
    quality_score,
    rank_offers,
)

PINNED_TODAY = date(2027, 1, 1)


def _brief(**overrides):
    payload = {
        "city": "上海",
        "checkin": "2027-01-10",
        "checkout": "2027-01-12",
        "budget_per_night": 800,
        "party": "带老人",
        "preferences": ["含早", "安静"],
    }
    payload.update(overrides)
    return TripBrief.model_validate(payload, context={"today": PINNED_TODAY})


def _offer(
    hotel_id,
    price,
    rating=4.5,
    lat=31.23,
    lon=121.47,
    breakfast=False,
    *,
    review_count=1000,
    cancelable=None,
    price_status="live",
    source="test",
    link="",
    fetched_at="2026-11-26T00:00:00Z",
):
    return HotelOffer(
        hotel_id=hotel_id,
        name=hotel_id,
        area="静安寺",
        rating=rating,
        review_count=review_count,
        price_cny=price,
        price_status=price_status,
        fetched_at=fetched_at,
        source=source,
        link=link,
        lat=lat,
        lon=lon,
        breakfast=breakfast,
        cancelable=cancelable,
    )


def _tradeoffs_for(brief, **offer_kwargs):
    price = offer_kwargs.pop("price", 700)
    ranked = rank_offers([_offer("h", price, **offer_kwargs)], brief)
    return build_hotel_tradeoffs(ranked[0], brief)


def test_score_components():
    assert budget_score(700, 800) == 1.0
    assert budget_score(1200, 800) == 0.0
    assert 0.0 < budget_score(1000, 800) < 1.0
    assert location_score(0.0) == 1.0
    assert location_score(None) == 0.5


def test_quality_score_blends_rating_and_review_confidence():
    top = _offer("top", 700, rating=5.0, review_count=1000)
    assert quality_score(top, []) == pytest.approx(0.85)

    sparse = _offer("sparse", 700, rating=4.0, review_count=0)
    dense = _offer("dense", 700, rating=4.0, review_count=1000)
    assert quality_score(dense, []) > quality_score(sparse, [])


def test_quality_score_breakfast_unknown_is_neutral():
    no = _offer("no", 700, breakfast=False)
    unknown = _offer("unknown", 700, breakfast=None)
    yes = _offer("yes", 700, breakfast=True)
    no_score = quality_score(no, ["含早"])
    unknown_score = quality_score(unknown, ["含早"])
    yes_score = quality_score(yes, ["含早"])
    assert no_score < unknown_score < yes_score
    assert yes_score - unknown_score == pytest.approx(unknown_score - no_score)


def test_quality_score_cancelable_unknown_is_neutral():
    blocked = _offer("blocked", 700, cancelable=False)
    unknown = _offer("unknown", 700, cancelable=None)
    free = _offer("free", 700, cancelable=True)
    assert (
        quality_score(blocked, ["可取消"])
        < quality_score(unknown, ["可取消"])
        < quality_score(free, ["可取消"])
    )


def test_rank_prefers_central_in_budget_hotel():
    brief = _brief()
    near = _offer("near", 700, rating=4.5)
    far = _offer("far", 400, rating=3.0, lat=31.30, lon=121.60)
    ranked = rank_offers([far, near], brief)
    assert [item.offer.hotel_id for item in ranked][0] == "near"
    assert ranked[0].distance_km is not None


def test_rank_offers_is_input_order_independent():
    brief = _brief()
    offers = [
        _offer("a", 700, rating=4.6),
        _offer("b", 650, rating=4.7),
        _offer("c", 900, rating=4.2, lat=31.28, lon=121.52),
        _offer("a", 680, rating=4.6),
    ]
    forward = rank_offers(offers, brief)
    backward = rank_offers(list(reversed(offers)), brief)
    assert [
        (item.offer.hotel_id, item.score, item.distance_km) for item in forward
    ] == [
        (item.offer.hotel_id, item.score, item.distance_km) for item in backward
    ]
    cheapest_a = next(item for item in forward if item.offer.hotel_id == "a")
    assert cheapest_a.offer.price_cny == 680


def test_rank_offers_dedupes_by_hotel_id():
    brief = _brief()
    ranked = rank_offers(
        [
            _offer("dup", 700, rating=4.5),
            _offer("dup", 520, rating=4.5),
            _offer("other", 650, rating=4.4),
        ],
        brief,
    )
    ids = [item.offer.hotel_id for item in ranked]
    assert ids.count("dup") == 1
    dup = next(item for item in ranked if item.offer.hotel_id == "dup")
    assert dup.offer.price_cny == 520
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert [hotel.hotel_id for hotel in card.hotels].count("dup") == 1


def test_rank_offers_weight_override_changes_order():
    brief = _brief()
    near = _offer("near", 700, rating=4.5)
    far = _offer("far", 400, rating=3.0, lat=31.30, lon=121.60)
    assert rank_offers([far, near], brief)[0].offer.hotel_id == "near"
    budget_only = rank_offers(
        [near, far],
        brief,
        weights={"budget": 1.0, "location": 0.0, "quality": 0.0},
    )
    assert budget_only[0].offer.hotel_id == "far"


@pytest.mark.parametrize(
    "weights",
    [
        {"budget": 0.2, "location": 0.2, "quality": 0.2},
        {"budget": 0.5, "location": 0.3, "quality": 0.3},
    ],
)
def test_rank_offers_rejects_invalid_weight_sum(weights):
    with pytest.raises(ValueError, match="sum to 1.0"):
        rank_offers([_offer("h", 700)], _brief(), weights=weights)


def test_rank_offers_rejects_unknown_weight_key():
    with pytest.raises(ValueError, match="unknown weight keys"):
        rank_offers(
            [_offer("h", 700)],
            _brief(),
            weights={
                "budget": 1.0,
                "location": 0.0,
                "quality": 0.0,
                "vibe": 0.0,
            },
        )


def test_template_card_uses_provider_prices():
    brief = _brief()
    offers = [_offer("h-a", 688, breakfast=True), _offer("h-b", 980, rating=4.2)]
    ranked = rank_offers(offers, brief)
    card = template_card(
        brief,
        ranked,
        context={
            "weather": {
                "summary": "多云，8–16°C",
                "source": "open-meteo",
                "fetched_at": "2026-11-26T00:00:00Z",
            }
        },
        web_results=[],
        model="scripted",
        cost_cny=0.0,
    )

    assert card.hotels[0].price_cny == 688.0
    assert card.hotels[0].price_source == "test"
    assert card.hotels[0].booking_url.startswith(f"/go/{card.card_id}/")
    assert card.sources[0]["id"] == "src_hotel"
    assert card.sources[0]["title"] == "test"
    assert card.context["weather"]["source_id"] == "src_weather"
    assert card.disclaimer
    assert card.recommendation["budget_pick"] in {"h-a", "h-b"}
    assert len(card.hotels) <= 3


def test_template_card_rejects_empty_ranked():
    assert issubclass(NoCandidatesError, ValueError)
    with pytest.raises(NoCandidatesError):
        template_card(_brief(), [], {}, [], model="scripted", cost_cny=0.0)


def test_template_card_rejects_non_positive_max_hotels():
    ranked = rank_offers([_offer("h", 700)], _brief())
    with pytest.raises(NoCandidatesError):
        template_card(
            _brief(),
            ranked,
            {},
            [],
            model="scripted",
            cost_cny=0.0,
            max_hotels=0,
        )


def test_five_offers_yield_three_hotels_and_specific_why_not():
    brief = _brief()
    offers = [
        _offer("h1", 600, rating=4.8),
        _offer("h2", 650, rating=4.6),
        _offer("h3", 700, rating=4.5),
        _offer("h4", 1200, rating=4.5),
        _offer("h5", 680, rating=3.5, lat=31.35, lon=121.65),
    ]
    ranked = rank_offers(offers, brief)
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert len(card.hotels) == 3
    assert len(card.why_not) == 2
    reasons = {entry["name"]: entry["reason"] for entry in card.why_not}
    assert "比预算高" in reasons["h4"]
    assert "比首选远" in reasons["h5"]


def test_missing_coordinates_use_neutral_location_and_skip_distance():
    brief = _brief()
    offers = [
        _offer("a", 600, rating=4.6, lat=None, lon=None),
        _offer("b", 650, rating=4.5, lat=None, lon=None),
    ]
    ranked = rank_offers(offers, brief)
    assert all(item.distance_km is None for item in ranked)
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert card.recommendation["location_pick"] is None
    assert "位置数据暂缺" in card.recommendation["summary"]
    assert all(
        "距" not in reason
        for hotel in card.hotels
        for reason in hotel.reasons
    )


def test_breakfast_preference_reason_ordered_first():
    brief = _brief()
    ranked = rank_offers(
        [_offer("with-breakfast", 650, rating=4.8, breakfast=True)], brief
    )
    reasons = build_hotel_reasons(ranked[0], brief)
    assert len(reasons) <= 3
    assert reasons[0] == "含早餐，出行更省心"


def test_tradeoffs_cover_distance_rating_uncertainty_and_price_status():
    brief = _brief()
    assert any(
        "略远" in item
        for item in _tradeoffs_for(
            brief, price=700, rating=4.5, lat=31.35, lon=121.65
        )
    )
    assert any(
        "低于 4.0" in item
        for item in _tradeoffs_for(brief, price=700, rating=3.5)
    )
    assert any(
        "不是实时价" in item
        for item in _tradeoffs_for(
            brief, price=700, rating=4.5, price_status="cached"
        )
    )
    assert any(
        "早餐信息未确认" in item
        for item in _tradeoffs_for(
            brief, price=700, rating=4.5, breakfast=None
        )
    )
    assert any(
        "比预算高" in item
        for item in _tradeoffs_for(brief, price=900, rating=4.5)
    )
    cancelable_brief = _brief(preferences=["可取消"])
    assert any(
        "取消政策未确认" in item
        for item in _tradeoffs_for(
            cancelable_brief, price=700, rating=4.5, cancelable=None
        )
    )
    crowded = _tradeoffs_for(
        brief, price=900, rating=3.0, lat=31.35, lon=121.65, price_status="stale"
    )
    assert len(crowded) <= 2


def test_why_not_flags_low_rating():
    brief = _brief(preferences=[])
    ranked = rank_offers(
        [
            _offer("a", 600, rating=4.8),
            _offer("b", 650, rating=4.7),
            _offer("c", 700, rating=4.6),
            _offer("low", 650, rating=4.0),
        ],
        brief,
    )
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert len(card.why_not) == 1
    entry = card.why_not[0]
    assert entry["name"] == "low"
    assert "低于已选酒店" in entry["reason"]


def test_why_not_falls_back_to_score_comparison():
    brief = _brief(preferences=[])
    offers = [
        _offer("h1", 600),
        _offer("h2", 650),
        _offer("h3", 700),
        _offer("h4", 750),
    ]
    ranked = rank_offers(offers, brief)
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert len(card.why_not) == 1
    entry = card.why_not[0]
    assert entry["name"] == "h4"
    assert "综合匹配分" in entry["reason"]
    assert "第 3 名" in entry["reason"]


def test_recommendation_for_single_hotel():
    brief = _brief()
    ranked = rank_offers([_offer("only", 700)], brief)
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert card.recommendation["budget_pick"] == "only"
    assert card.recommendation["location_pick"] == "only"
    assert card.recommendation["summary"] == "本次只有only符合条件"


def test_recommendation_merges_identical_picks():
    brief = _brief()
    ranked = rank_offers(
        [_offer("a", 600, rating=4.8), _offer("b", 900, rating=4.2)], brief
    )
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert card.recommendation["budget_pick"] == "a"
    assert card.recommendation["location_pick"] == "a"
    assert card.recommendation["summary"] == "预算和位置都优先选a"


def test_recommendation_uses_distinct_picks():
    brief = _brief()
    cheap_far = _offer("cheap", 500, lat=31.35, lon=121.65)
    central = _offer("central", 700)
    ranked = rank_offers([central, cheap_far], brief)
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert card.recommendation["budget_pick"] == "cheap"
    assert card.recommendation["location_pick"] == "central"
    assert (
        card.recommendation["summary"]
        == "预算优先选cheap，位置优先选central"
    )


def test_booking_url_quotes_hotel_id():
    brief = _brief()
    ranked = rank_offers([_offer("h/1 号", 700)], brief)
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    assert (
        card.hotels[0].booking_url
        == f"/go/{card.card_id}/h%2F1%20%E5%8F%B7"
    )


def test_source_list_uses_hotel_source_metadata():
    brief = _brief()
    offers = [
        _offer(
            "a",
            600,
            source="serpapi-google-hotels",
            fetched_at="2026-11-26T00:00:00Z",
        ),
        _offer(
            "b",
            650,
            source="serpapi-google-hotels",
            link="https://example.com/b",
            fetched_at="2026-11-27T00:00:00Z",
        ),
    ]
    ranked = rank_offers(offers, brief)
    card = template_card(brief, ranked, {}, [], model="scripted", cost_cny=0.0)
    hotel_source = card.sources[0]
    assert hotel_source["id"] == "src_hotel"
    assert hotel_source["title"] == "SerpApi Google Hotels"
    assert hotel_source["url"] == "https://example.com/b"
    assert hotel_source["fetched_at"] == "2026-11-27T00:00:00Z"


def test_none_context_block_is_ignored():
    brief = _brief()
    ranked = rank_offers([_offer("h", 700, breakfast=True)], brief)
    card = template_card(
        brief,
        ranked,
        {"weather": None},
        [],
        model="scripted",
        cost_cny=0.0,
    )
    assert "weather" not in card.context
    assert all(entry["id"] != "src_weather" for entry in card.sources)
