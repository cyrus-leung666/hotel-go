import json
from datetime import date

import pytest

from stay_agent.llm import LLMResponse, ScriptedLLM, cost_cny
from stay_agent.product.models import HotelOffer, TripBrief, WebResult
from stay_agent.product.pagefetch import PageText
from stay_agent.product.scoring import rank_offers
from stay_agent.product.synthesis import (
    INJECTION_GUARD,
    _extract_json,
    safe_text,
    synthesize_card,
)

PINNED_TODAY = date(2027, 1, 1)


def _brief(**overrides):
    payload = {
        "city": "上海",
        "checkin": "2027-01-10",
        "checkout": "2027-01-12",
        "budget_per_night": 800,
        "party": "带老人",
        "preferences": ["含早"],
    }
    payload.update(overrides)
    return TripBrief.model_validate(payload, context={"today": PINNED_TODAY})


def _offer(hotel_id, price, rating=4.6, name=None):
    return HotelOffer(
        hotel_id=hotel_id,
        name=name or hotel_id,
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


def _web(snippet="静安寺比较安静"):
    return WebResult(
        id="web-abc",
        title="上海住宿攻略",
        url="https://example.com/a",
        snippet=snippet,
        fetched_at="2026-11-26T00:00:00Z",
        query="上海 酒店",
    )


def _draft(hotel_ids=("h-a", "h-b"), why_not=None):
    if why_not is None:
        why_not = [{"name": "某高分酒店", "reason": "位置在外滩，通勤太久"}]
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
        "why_not": why_not,
        "recommendation": {"summary": "预算优先 A，带父母更建议 B"},
    }


def _ranked(offers=None):
    if offers is None:
        offers = [_offer("h-a", 688), _offer("h-b", 980)]
    return rank_offers(offers, _brief())


def _run(script):
    ranked = _ranked()
    llm = ScriptedLLM([{"final": json.dumps(item)} for item in script])
    return synthesize_card(
        _brief(), ranked, {}, [_web()], [], llm=llm, model="scripted"
    )


class _RecordingLLM:
    model = "scripted"

    def __init__(self, content):
        self.content = content
        self.prompts = []

    def chat(self, messages, tools):
        self.prompts.append(messages[0]["content"])
        return LLMResponse(content=self.content)


class _TokenLLM:
    model = "scripted"

    def __init__(self, contents):
        self.contents = list(contents)
        self.prompts = []

    def chat(self, messages, tools):
        self.prompts.append(messages[0]["content"])
        content = self.contents.pop(0)
        return LLMResponse(
            content=content, prompt_tokens=1000, completion_tokens=100
        )


class _BoomLLM:
    model = "scripted"

    def __init__(self):
        self.calls = 0

    def chat(self, messages, tools):
        self.calls += 1
        raise RuntimeError("boom")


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


def test_synthesis_drops_price_text_and_uses_server_reasons():
    draft = _draft()
    draft["hotels"][0]["reasons"] = ["每晚只要 ¥12345，超划算"]
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    assert card.hotels[0].price_cny == 688.0
    reasons = " ".join(card.hotels[0].reasons)
    assert "12345" not in reasons
    # Server-generated template reasons are not sanitized away.
    assert "每晚约 ¥688，在预算内" in card.hotels[0].reasons


def test_synthesis_drops_promise_text():
    draft = _draft()
    draft["hotels"][0]["reasons"] = ["保证有房，放心订"]
    draft["hotels"][0]["tradeoffs"] = ["全网最低，手慢无"]
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    reasons = " ".join(card.hotels[0].reasons)
    tradeoffs = " ".join(card.hotels[0].tradeoffs)
    assert "保证有房" not in reasons
    assert "全网最低" not in tradeoffs
    assert "含早餐，出行更省心" in card.hotels[0].reasons


def test_synthesis_replaces_unsafe_summary_with_server_fallback():
    draft = _draft()
    draft["recommendation"] = {"summary": "每晚只要 ¥500，闭眼选"}
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    assert card.recommendation["summary"] == "预算和位置都优先选h-a"


def test_synthesis_uses_server_reasons_when_reasons_empty():
    draft = _draft()
    draft["hotels"][0]["reasons"] = []
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    assert card.hotels[0].reasons
    assert "含早餐，出行更省心" in card.hotels[0].reasons


def test_synthesis_accepts_fenced_json():
    ranked = _ranked()
    llm = ScriptedLLM([{"final": "```json\n" + json.dumps(_draft()) + "\n```"}])
    card, cost, error = synthesize_card(
        _brief(), ranked, {}, [_web()], [], llm=llm, model="scripted"
    )
    assert error is None
    assert card is not None
    assert len(card.hotels) == 2


def test_synthesis_accepts_prose_wrapped_json():
    ranked = _ranked()
    content = "这是结果：\n" + json.dumps(_draft()) + "\n希望有帮助。"
    llm = ScriptedLLM([{"final": content}])
    card, cost, error = synthesize_card(
        _brief(), ranked, {}, [_web()], [], llm=llm, model="scripted"
    )
    assert error is None
    assert card is not None
    assert len(card.hotels) == 2


def test_synthesis_prompt_contains_guard_and_candidates():
    ranked = _ranked()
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
    assert "SerpApi Google Hotels" in prompt


def test_synthesis_prompt_includes_origin_anchor_caps_and_delimiters():
    brief = _brief(origin="虹桥机场", notes="N" * 500)
    ranked = rank_offers([_offer("h-a", 688), _offer("h-b", 980)], brief)
    web = _web(snippet="S" * 300)
    page = PageText(
        url=web.url,
        title="上海住宿攻略",
        text="A" * 500,
        fetched_at="2026-11-26T00:00:00Z",
    )
    llm = _RecordingLLM(json.dumps(_draft()))
    card, cost, error = synthesize_card(
        brief, ranked, {}, [web], [page], llm=llm, model="scripted"
    )
    assert error is None
    prompt = llm.prompts[0]
    assert '"origin": "虹桥机场"' in prompt
    assert '"anchor": "上海市中心"' in prompt
    assert "N" * 500 in prompt
    assert "N" * 501 not in prompt
    assert "S" * 200 in prompt
    assert "S" * 201 not in prompt
    assert "A" * 400 in prompt
    assert "A" * 401 not in prompt
    assert "<brief>" in prompt and "</brief>" in prompt
    assert "<evidence>" in prompt and "</evidence>" in prompt
    assert INJECTION_GUARD in prompt


def test_synthesis_prompt_includes_matching_page_excerpt():
    ranked = _ranked()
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
    ranked = _ranked()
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
        "weather": {
            "summary": "多云，8–16°C",
            "source_id": "src_weather",
            "source": "open-meteo",
            "fetched_at": "2026-11-26T00:00:00Z",
        }
    }
    assert any(source["id"] == "src_weather" for source in card.sources)


def test_synthesis_drops_why_not_with_unknown_name():
    draft = _draft(why_not=[{"name": "不存在的酒店", "reason": "位置太远"}])
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    assert card.why_not == []


def test_synthesis_drops_why_not_naming_selected_hotel():
    draft = _draft(why_not=[{"name": "h-a", "reason": "位置太远"}])
    card, cost, error = _run([draft])
    assert error is None
    assert card is not None
    assert card.why_not == []


def test_synthesis_maps_why_not_to_server_candidate_name():
    offers = [
        _offer("h-a", 688),
        _offer("h-b", 700),
        _offer("h-c", 1000, name="外滩大酒店"),
    ]
    ranked = rank_offers(offers, _brief())

    by_id_draft = _draft(why_not=[{"name": "h-c", "reason": "价格偏高，通勤较远"}])
    card, cost, error = synthesize_card(
        _brief(),
        ranked,
        {},
        [_web()],
        [],
        llm=ScriptedLLM([{"final": json.dumps(by_id_draft)}]),
        model="scripted",
    )
    assert error is None
    assert card is not None
    assert card.why_not == [
        {"name": "外滩大酒店", "reason": "价格偏高，通勤较远"}
    ]

    by_name_draft = _draft(
        why_not=[{"name": "外滩大酒店", "reason": "价格偏高"}]
    )
    card, cost, error = synthesize_card(
        _brief(),
        ranked,
        {},
        [_web()],
        [],
        llm=ScriptedLLM([{"final": json.dumps(by_name_draft)}]),
        model="scripted",
    )
    assert error is None
    assert card is not None
    assert card.why_not == [{"name": "外滩大酒店", "reason": "价格偏高"}]


def test_synthesis_filters_malformed_why_not_before_cap():
    offers = [
        _offer("h-a", 688),
        _offer("h-b", 700),
        _offer("h-c", 980),
        _offer("h-d", 1200),
    ]
    ranked = rank_offers(offers, _brief())
    draft = _draft(
        ("h-a", "h-b"),
        why_not=[
            {"name": "", "reason": "空白名字"},
            {"name": "h-c", "reason": ""},
            {"name": "h-a", "reason": "已选酒店"},
            {"name": "ghost", "reason": "未知酒店"},
            {"name": "h-c", "reason": "价格高于已选酒店"},
            {"name": "h-d", "reason": "评分略低"},
        ],
    )
    card, cost, error = synthesize_card(
        _brief(),
        ranked,
        {},
        [_web()],
        [],
        llm=ScriptedLLM([{"final": json.dumps(draft)}]),
        model="scripted",
    )
    assert error is None
    assert card is not None
    assert card.why_not == [
        {"name": "h-c", "reason": "价格高于已选酒店"},
        {"name": "h-d", "reason": "评分略低"},
    ]


def test_synthesis_caps_hotels_at_max_hotels():
    offers = [_offer("h-a", 688), _offer("h-b", 700), _offer("h-c", 980)]
    ranked = rank_offers(offers, _brief())
    llm = ScriptedLLM([{"final": json.dumps(_draft(("h-a", "h-b", "h-c")))}])
    card, cost, error = synthesize_card(
        _brief(), ranked, {}, [_web()], [], llm=llm, model="scripted", max_hotels=2
    )
    assert error is None
    assert card is not None
    assert [hotel.hotel_id for hotel in card.hotels] == ["h-a", "h-b"]


def test_synthesis_cost_accumulates_across_two_failed_attempts():
    llm = _TokenLLM(
        [json.dumps(_draft(("h-z",))), json.dumps(_draft(("h-z",)))]
    )
    card, cost, error = synthesize_card(
        _brief(), _ranked(), {}, [_web()], [], llm=llm, model="scripted"
    )
    assert card is None
    assert error is not None
    assert "unknown hotel" in error
    assert cost == pytest.approx(2 * cost_cny(1000, 100))
    assert len(llm.prompts) == 2
    assert "unknown hotel ids" in llm.prompts[1]


def test_synthesis_card_cost_includes_failed_first_attempt():
    llm = _TokenLLM([json.dumps(_draft(("h-z",))), json.dumps(_draft())])
    card, cost, error = synthesize_card(
        _brief(), _ranked(), {}, [_web()], [], llm=llm, model="scripted"
    )
    assert error is None
    assert card is not None
    assert cost == pytest.approx(2 * cost_cny(1000, 100))
    assert card.cost_cny == cost


def test_synthesis_no_candidates_returns_early_without_llm():
    llm = _TokenLLM([json.dumps(_draft())])
    card, cost, error = synthesize_card(
        _brief(), [], {}, [], [], llm=llm, model="scripted"
    )
    assert card is None
    assert cost == 0.0
    assert error == "no candidates"
    assert llm.prompts == []


def test_synthesis_rejects_invalid_max_hotels_without_llm():
    llm = _TokenLLM([json.dumps(_draft())])
    card, cost, error = synthesize_card(
        _brief(),
        _ranked(),
        {},
        [],
        [],
        llm=llm,
        model="scripted",
        max_hotels=0,
    )
    assert card is None
    assert cost == 0.0
    assert error == "max_hotels must be >= 1"
    assert llm.prompts == []


def test_synthesis_returns_llm_error_without_retry():
    llm = _BoomLLM()
    card, cost, error = synthesize_card(
        _brief(), _ranked(), {}, [], [], llm=llm, model="scripted"
    )
    assert card is None
    assert cost == 0.0
    assert error is not None
    assert error.startswith("llm error:")
    assert llm.calls == 1


def test_safe_text_sanitizes_and_caps():
    assert safe_text("含早餐，出行更省心", 80) == "含早餐，出行更省心"
    assert safe_text("每晚只要 ¥12345，超划算", 80) == ""
    assert safe_text("保证最低价", 80) == ""
    assert safe_text("  多  空格  ", 80) == "多 空格"
    assert len(safe_text("长" * 100, 80)) == 80


def test_extract_json_tolerates_prose_and_multiple_objects():
    assert _extract_json('前言 {"a": 1} 后记') == {"a": 1}
    assert _extract_json('{"a": 1}{"b": 2}') == {"a": 1}
    assert _extract_json("```json\n{\"a\": 1}\n```") == {"a": 1}


def test_extract_json_rejects_non_object():
    with pytest.raises(ValueError, match="JSON object"):
        _extract_json("前言 [1, 2] 后记")
