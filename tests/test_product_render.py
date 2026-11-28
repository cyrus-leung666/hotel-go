import json
from datetime import date

from typer.testing import CliRunner

from stay_agent.cli import app
from stay_agent.product.models import CardHotel, DecisionCard, TripBrief
from stay_agent.product.render import render_card_html


def _card(**overrides):
    brief = TripBrief.model_validate(
        {
            "city": "上海",
            "checkin": "2027-01-10",
            "checkout": "2027-01-12",
            "budget_per_night": 800,
            "party": "带老人",
            "preferences": ["含早", "安静"],
            "origin": "虹桥机场",
            "notes": "想去外滩和武康路",
        },
        context={"today": date(2027, 1, 1)},
    )
    hotel = CardHotel(
        hotel_id="h1",
        name="示例酒店",
        rating=4.5,
        review_count=120,
        price_cny=688.0,
        price_status="live",
        fetched_at="2026-11-29T00:00:00+00:00",
        price_source="serpapi-google-hotels",
        distance_to_anchor_km=1.2,
        anchor="上海市中心",
        breakfast=True,
        reasons=["含早餐，出行更省心", "距上海市中心约 1.2 km"],
        tradeoffs=["周末大堂较吵"],
        evidence_ids=["src_hotel"],
        booking_url="/go/card_test/h1",
    )
    card = DecisionCard(
        card_id="card_test",
        share_id="s_test",
        brief=brief,
        hotels=[hotel],
        why_not=[{"name": "某高分酒店", "reason": "位置在外滩，通勤太远"}],
        context={
            "weather": {
                "summary": "多云，14–21°C",
                "source_id": "src_weather",
                "source": "open-meteo",
                "fetched_at": "2026-11-29T00:00:00+00:00",
            },
            "traffic": {
                "summary": "虹桥机场→上海市中心 约 31 分钟",
                "source_id": "src_traffic",
                "source": "amap",
                "fetched_at": "2026-11-29T00:00:00+00:00",
            },
            "events": {
                "summary": "同期有 2 场活动",
                "source_id": "src_events",
                "source": "serpapi-google-events",
                "fetched_at": "2026-11-29T00:00:00+00:00",
            },
        },
        recommendation={
            "budget_pick": "h1",
            "location_pick": "h1",
            "summary": "优先选示例酒店，兼顾预算与位置。",
        },
        sources=[
            {
                "id": "src_hotel",
                "kind": "hotel",
                "title": "SerpApi Google Hotels",
                "url": "https://example.com/hotels",
                "fetched_at": "2026-11-29T00:00:00+00:00",
            },
            {
                "id": "web-1",
                "kind": "web",
                "title": "上海住宿攻略",
                "url": "https://example.com/a",
                "fetched_at": "2026-11-29T00:00:00+00:00",
            },
            {
                "id": "src_weather",
                "kind": "weather",
                "title": "open-meteo",
                "url": "",
                "fetched_at": "2026-11-29T00:00:00+00:00",
            },
        ],
        disclaimer="价格与库存以预订页为准。",
        generated_at="2026-11-29T00:36:00+00:00",
        model="deepseek-flash",
        cost_cny=0.0135,
    )
    for key, value in overrides.items():
        setattr(card, key, value)
    return card


def test_render_includes_core_sections():
    html = render_card_html(_card())

    assert html.startswith("<!doctype html>")
    assert "示例酒店" in html
    assert "¥688" in html
    assert "含早餐，出行更省心" in html
    assert "周末大堂较吵" in html
    assert "多云，14–21°C" in html
    assert "虹桥机场→上海市中心 约 31 分钟" in html
    assert "上海住宿攻略" in html
    assert "价格与库存以预订页为准" in html
    assert "deepseek-flash" in html
    assert "信息完整" in html


def test_render_escapes_user_text():
    card = _card()
    card.brief.notes = '<script>alert("x")</script>'
    card.hotels[0].name = "<b>酒店</b>"

    html = render_card_html(card)

    assert "<script>alert" not in html
    assert "&lt;script&gt;alert" in html
    assert "<b>酒店</b>" not in html
    assert "&lt;b&gt;酒店&lt;/b&gt;" in html


def test_render_rejects_javascript_booking_url():
    card = _card()
    card.hotels[0].booking_url = "javascript:alert(1)"

    html = render_card_html(card)

    assert 'href="javascript:' not in html
    assert "is-disabled" in html


def test_render_relative_booking_url_requires_base_url():
    card = _card()

    bare = render_card_html(card)
    assert 'href="/go/card_test/h1"' not in bare
    assert "is-disabled" in bare

    linked = render_card_html(card, base_url="https://stay.example")
    assert 'href="https://stay.example/go/card_test/h1"' in linked


def test_render_partial_and_missing_context():
    card = _card()
    card.hotels[0].price_cny = None
    card.hotels[0].price_status = "unavailable"
    card.context.pop("weather")
    payload = {
        "status": "partial",
        "card": card.model_dump(mode="json"),
        "steps": [
            {"step": "weather", "status": "failed", "error": "timeout"},
            {"step": "page_3", "status": "failed", "error": "no article text extracted"},
        ],
    }

    html = render_card_html(payload)

    assert "部分来源缺失" in html
    assert "价格暂不可用" in html
    assert "天气" in html
    assert "暂不可用" in html
    assert "查看缺失来源" in html
    assert "no article text extracted" in html


def test_render_accepts_research_result():
    payload = {
        "status": "ready",
        "card": _card().model_dump(mode="json"),
        "steps": [],
    }

    html = render_card_html(payload)

    assert "信息完整" in html
    assert "示例酒店" in html
    assert "查看缺失来源" not in html


def test_render_cli_writes_html(tmp_path):
    payload = {
        "status": "partial",
        "card": _card().model_dump(mode="json"),
        "steps": [],
    }
    src = tmp_path / "card.json"
    src.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "card.html"

    result = CliRunner().invoke(
        app, ["render", "--card", str(src), "--out", str(out)]
    )

    assert result.exit_code == 0, result.output
    text = out.read_text(encoding="utf-8")
    assert "<!doctype html>" in text
    assert "示例酒店" in text


def test_render_cli_rejects_invalid_json(tmp_path):
    src = tmp_path / "bad.json"
    src.write_text("{nope", encoding="utf-8")

    result = CliRunner().invoke(
        app, ["render", "--card", str(src), "--out", str(tmp_path / "x.html")]
    )

    assert result.exit_code != 0
    assert "invalid card JSON" in result.output
