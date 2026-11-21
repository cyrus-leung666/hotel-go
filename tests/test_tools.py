from __future__ import annotations

from pathlib import Path

from stay_agent.models import ToolCall
from stay_agent.tools import ToolRegistry


def make_registry(conn, settings, faults=None) -> ToolRegistry:
    return ToolRegistry(conn, settings.output_dir, faults=faults)


def test_search_filters(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.search_hotels({
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
        "max_price": 500,
        "min_rating": 4.5,
        "limit": 5,
    })
    assert result["count"] == 2
    assert result["nights"] == 2
    assert all(o["price"] <= 500 for o in result["offers"])
    assert all(o["rating"] >= 4.5 for o in result["offers"])
    assert {o["id"] for o in result["offers"]} == {"h1", "h2"}


def test_search_brand_filter(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.search_hotels({
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
        "brand": "湾景",
    })
    assert result["count"] == 1
    assert result["offers"][0]["id"] == "h1"


def test_room_types_and_history(conn, settings):
    tools = make_registry(conn, settings)
    rooms = tools.get_room_types({
        "hotel_id": "h1",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
    })
    assert len(rooms["room_types"]) == 3
    assert all(r["nights"] == 2 for r in rooms["room_types"])

    history = tools.get_price_history({
        "hotel_id": "h1",
        "room_type": "高级大床房",
        "days": 14,
        "end_date": "2026-12-22",
    })
    assert history["days"] == 14
    assert history["min"] <= history["max"]
    assert history["points"][-1]["date"] == "2026-12-22"


def test_compare_prices(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.compare_prices({
        "hotel_ids": ["h1", "h2"],
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
    })
    assert len(result["hotels"]) == 2
    assert all(h["available"] for h in result["hotels"])
    assert all(h["delta_vs_avg"] is not None for h in result["hotels"])


def test_export_csv_stays_in_outputs(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.export_csv({
        "rows": [{"hotel": "h1", "price": 400}, {"hotel": "h2", "price": 420}],
        "filename": "../evil.csv",
    })
    path = Path(result["path"])
    assert path.name == "evil.csv"
    assert path.parent == settings.output_dir.resolve()
    assert path.exists()
    assert "hotel,price" in path.read_text(encoding="utf-8-sig")


def test_export_rejects_empty_rows(conn, settings):
    tools = make_registry(conn, settings)
    try:
        tools.export_csv({"rows": []})
    except ValueError as exc:
        assert "non-empty" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_fault_injection(conn, settings):
    tools = make_registry(conn, settings, faults={"search_hotels": "timeout"})
    result = tools.call(ToolCall(id="c1", name="search_hotels", arguments={}))
    assert result.ok is False
    assert "timeout" in (result.error or "")


def test_unknown_tool(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.call(ToolCall(id="c1", name="book_hotel", arguments={}))
    assert result.ok is False
    assert "unknown tool" in (result.error or "")


def test_find_hotel_by_name(conn, settings):
    tools = make_registry(conn, settings)

    found = tools.find_hotel({"name": "福田中心"})
    assert found["count"] == 1
    assert found["hotels"][0]["id"] == "h4"

    missing = tools.find_hotel({"name": "不存在的酒店"})
    assert missing["count"] == 0


def test_find_hotel_filters_district(conn, settings):
    tools = make_registry(conn, settings)

    found = tools.find_hotel({"name": "南山", "district": "福田区"})
    assert found["count"] == 0


def test_data_coverage(conn, settings):
    tools = make_registry(conn, settings)
    assert tools.data_coverage() == ("2026-12-01", "2026-12-30")


def test_fault_plan_retries_then_succeeds(conn, settings):
    tools = make_registry(conn, settings, faults={"search_hotels": ["http_500", "ok"]})
    args = {
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
    }
    first = tools.call(ToolCall(id="c1", name="search_hotels", arguments=args))
    assert first.ok is False
    assert "500" in (first.error or "")

    second = tools.call(ToolCall(id="c2", name="search_hotels", arguments=args))
    assert second.ok is True
    assert second.content["count"] == 4


def test_response_lost_after_execute(conn, settings):
    tools = make_registry(conn, settings, faults={"export_csv": ["response_lost"]})
    result = tools.call(ToolCall(
        id="c1",
        name="export_csv",
        arguments={"rows": [{"hotel": "h1"}], "filename": "lost.csv"},
    ))
    assert result.ok is False
    assert "response_lost" in (result.error or "")
    assert (settings.output_dir / "lost.csv").exists()


def test_search_is_idempotent(conn, settings):
    tools = make_registry(conn, settings)
    args = {
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
    }
    assert tools.search_hotels(args) == tools.search_hotels(args)


def test_export_csv_is_idempotent(conn, settings):
    tools = make_registry(conn, settings)
    args = {
        "rows": [{"hotel": "h1", "price": 400}],
        "filename": "repeat.csv",
    }
    first = tools.export_csv(args)
    first_text = Path(first["path"]).read_text(encoding="utf-8-sig")
    second = tools.export_csv(args)
    second_text = Path(second["path"]).read_text(encoding="utf-8-sig")

    assert first == second
    assert first_text == second_text
    assert second_text.count("h1") == 1


def test_retry_after_response_lost_does_not_duplicate(conn, settings):
    tools = make_registry(conn, settings, faults={"export_csv": ["response_lost", "ok"]})
    args = {
        "rows": [{"hotel": "h1", "price": 400}],
        "filename": "retry.csv",
    }
    first = tools.call(ToolCall(id="c1", name="export_csv", arguments=args))
    second = tools.call(ToolCall(id="c2", name="export_csv", arguments=args))

    assert first.ok is False
    assert second.ok is True
    text = Path(second.content["path"]).read_text(encoding="utf-8-sig")
    assert text.count("hotel,price") == 1
    assert text.count("h1") == 1
