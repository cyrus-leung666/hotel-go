import json
from datetime import date

from stay_agent.llm import LLMResponse, ScriptedLLM
from stay_agent.product.models import HotelOffer, TripBrief, WebResult
from stay_agent.product.pagefetch import PageText
from stay_agent.product.scoring import rank_offers
from stay_agent.product.synthesis import INJECTION_GUARD, synthesize_card

PINNED_TODAY = date(2027, 1, 1)


def _brief():
    return TripBrief.model_validate({
        "city": "上海",
        "checkin": "2027-01-10",
        "checkout": "2027-01-12",
        "budget_per_night": 800,
        "party": "带老人",
        "preferences": ["含早"],
    }, context={"today": PINNED_TODAY})


def _offer(hotel_id, price, rating=4.6):
    return HotelOffer(
        hotel_id=hotel_id,
        name=hotel_id,
        area="静安寺",
        rating=rating,
        review_count=1000,
        price_cny=price,
        fetched_at="2026-11-26T00:00:00Z",
        source="test",
        lat=31.23,
        lon=121.47,
        breakfast=True,
    )


def _web():
    return WebResult(
        id="web-abc",
        title="上海住宿攻略",
        url="https://example.com/a",
        snippet="静安寺比较安静",
        fetched_at="2026-11-26T00:00:00Z",
        query="上海 酒店",
    )


def _draft(hotel_ids=("h-a", "h-b")):
    return {
        "hotels": [
            {
                "hotel_id": hotel_id,
                "reasons": ["静安寺地铁站步行 8 分钟", "含早适合带父母"],
                "tradeoffs": [],
                "evidence_ids": ["src_hotel", "web-abc", "bogus-id"],
            }
            for hotel_id in hotel_ids
        ],
        "why_not": [{"name": "某高分酒店", "reason": "位置在外滩，通勤太久"}],
        "recommendation": {"summary": "预算优先 A，带父母更建议 B"},
    }


def _run(script):
    offers = [_offer("h-a", 688), _offer("h-b", 980)]
    ranked = rank_offers(offers, _brief())
    llm = ScriptedLLM([{"final": json.dumps(item)} for item in script])
    return synthesize_card(
        _brief(), ranked, {}, [_web()], [], llm=llm, model="scripted"
    )


def test_synthesis_uses_server_prices_and_filters_evidence():
    card, cost, error = _run([_draft()])
    assert error is None
    assert card is not None
    assert card.hotels[0].price_cny == 688.0
    assert card.hotels[1].price_cny == 980.0
    assert card.hotels[0].evidence_ids == ["src_hotel", "web-abc"]
    assert card.sources
    assert card.model == "scripted"


def test_synthesis_retries_once_on_invalid_hotel_id():
    card, cost, error = _run([_draft(("h-z",)), _draft()])
    assert error is None
    assert card is not None
    assert len(card.hotels) == 2


def test_synthesis_falls_back_to_template_input_after_two_failures():
    card, cost, error = _run([_draft(("h-z",)), _draft(("h-z",))])
    assert card is None
    assert error is not None
    assert "unknown hotel" in error


def test_synthesis_dedupes_duplicate_hotel_ids():
    card, cost, error = _run([_draft(("h-a", "h-a", "h-b"))])
    assert error is None
    assert card is not None
    assert [hotel.hotel_id for hotel in card.hotels] == ["h-a", "h-b"]


def test_synthesis_falls_back_to_hotel_source_when_all_evidence_invalid():
    draft = _draft()
    for hotel in draft["hotels"]:
        hotel["evidence_ids"] = ["missing-1", "missing-2"]
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    assert all(hotel.evidence_ids == ["src_hotel"] for hotel in card.hotels)


def test_synthesis_retries_when_draft_has_one_hotel():
    card, cost, error = _run([_draft(("h-a",)), _draft()])
    assert error is None
    assert card is not None
    assert len(card.hotels) == 2


def test_synthesis_price_comes_from_offer_not_reason_text():
    draft = _draft()
    draft["hotels"][0]["reasons"] = ["每晚只要 ¥12345，超划算"]
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    assert card.hotels[0].price_cny == 688.0


def test_synthesis_accepts_fenced_json():
    offers = [_offer("h-a", 688), _offer("h-b", 980)]
    ranked = rank_offers(offers, _brief())
    llm = ScriptedLLM([{"final": "```json\n" + json.dumps(_draft()) + "\n```"}])
    card, cost, error = synthesize_card(
        _brief(), ranked, {}, [_web()], [], llm=llm, model="scripted"
    )
    assert error is None
    assert card is not None
    assert len(card.hotels) == 2


class _RecordingLLM:
    model = "scripted"

    def __init__(self, content):
        self.content = content
        self.prompts = []

    def chat(self, messages, tools):
        self.prompts.append(messages[0]["content"])
        return LLMResponse(content=self.content)


def test_synthesis_prompt_contains_guard_and_candidates():
    offers = [_offer("h-a", 688), _offer("h-b", 980)]
    ranked = rank_offers(offers, _brief())
    llm = _RecordingLLM(json.dumps(_draft()))
    card, cost, error = synthesize_card(
        _brief(), ranked, {}, [_web()], [], llm=llm, model="scripted"
    )
    assert error is None
    assert card is not None
    prompt = llm.prompts[0]
    assert INJECTION_GUARD in prompt
    assert "h-a" in prompt
    assert "h-b" in prompt
    assert "web-abc" in prompt


def test_synthesis_prompt_includes_matching_page_excerpt():
    offers = [_offer("h-a", 688), _offer("h-b", 980)]
    ranked = rank_offers(offers, _brief())
    page = PageText(
        url="https://example.com/a",
        title="上海住宿攻略",
        text="A" * 500,
        fetched_at="2026-11-26T00:00:00Z",
    )
    llm = _RecordingLLM(json.dumps(_draft()))
    card, cost, error = synthesize_card(
        _brief(), ranked, {}, [_web()], [page], llm=llm, model="scripted"
    )
    assert error is None
    assert "A" * 400 in llm.prompts[0]
    assert "A" * 401 not in llm.prompts[0]


def test_synthesis_normalizes_context_blocks():
    offers = [_offer("h-a", 688), _offer("h-b", 980)]
    ranked = rank_offers(offers, _brief())
    context = {
        "weather": {
            "summary": "多云，8–16°C",
            "source": "open-meteo",
            "fetched_at": "2026-11-26T00:00:00Z",
            "days": [],
        },
        "broken": None,
    }
    llm = ScriptedLLM([{"final": json.dumps(_draft())}])
    card, cost, error = synthesize_card(
        _brief(), ranked, context, [_web()], [], llm=llm, model="scripted"
    )
    assert error is None
    assert card is not None
    assert card.context == {
        "weather": {"summary": "多云，8–16°C", "source_id": "src_weather"}
    }
    assert any(source["id"] == "src_weather" for source in card.sources)
