from datetime import date, timedelta

from stay_agent.product.card import template_card
from stay_agent.product.models import HotelOffer, TripBrief
from stay_agent.product.scoring import budget_score, location_score, rank_offers

TODAY = date.today()


def _brief():
    return TripBrief.model_validate({
        "city": "上海",
        "checkin": (TODAY + timedelta(days=10)).isoformat(),
        "checkout": (TODAY + timedelta(days=12)).isoformat(),
        "budget_per_night": 800,
        "party": "带老人",
        "preferences": ["含早", "安静"],
    })


def _offer(hotel_id, price, rating=4.5, lat=31.23, lon=121.47, breakfast=False):
    return HotelOffer(
        hotel_id=hotel_id,
        name=hotel_id,
        area="静安寺",
        rating=rating,
        review_count=1000,
        price_cny=price,
        fetched_at="2026-11-26T00:00:00Z",
        source="test",
        lat=lat,
        lon=lon,
        breakfast=breakfast,
    )


def test_score_components():
    assert budget_score(700, 800) == 1.0
    assert budget_score(1200, 800) == 0.0
    assert 0.0 < budget_score(1000, 800) < 1.0
    assert location_score(0.0) == 1.0
    assert location_score(None) == 0.5


def test_rank_prefers_central_in_budget_hotel():
    brief = _brief()
    near = _offer("near", 700, rating=4.5)
    far = _offer("far", 400, rating=3.0, lat=31.30, lon=121.60)
    ranked = rank_offers([far, near], brief)
    assert [item.offer.hotel_id for item in ranked][0] == "near"
    assert ranked[0].distance_km is not None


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
    assert card.context["weather"]["source_id"] == "src_weather"
    assert card.disclaimer
    assert card.recommendation["budget_pick"] in {"h-a", "h-b"}
    assert len(card.hotels) <= 3
