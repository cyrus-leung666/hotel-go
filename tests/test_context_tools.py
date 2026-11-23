from __future__ import annotations

from pathlib import Path

import pytest

from stay_agent.models import ToolCall
from stay_agent.tools import TOOL_SCHEMAS, ToolRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTEXT_FILE = REPO_ROOT / "data" / "synthetic_context.json"


def make_registry(conn, settings, faults=None) -> ToolRegistry:
    return ToolRegistry(
        conn,
        settings.output_dir,
        faults=faults,
        context_path=CONTEXT_FILE,
    )


def test_new_tools_are_exposed(conn, settings):
    tools = make_registry(conn, settings)
    names = {schema["function"]["name"] for schema in TOOL_SCHEMAS}

    assert {"get_weather", "get_traffic", "search_events"} <= names
    assert {"get_weather", "get_traffic", "search_events"} <= set(tools.handlers)


def test_weather_filters_stay_dates(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.get_weather({
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
    })

    assert result["source"] == "synthetic"
    assert [day["date"] for day in result["days"]] == ["2026-12-20", "2026-12-21"]
    assert all("temp_min_c" in day for day in result["days"])


def test_weather_rejects_unknown_district(conn, settings):
    tools = make_registry(conn, settings)

    with pytest.raises(ValueError, match="no synthetic weather"):
        tools.get_weather({
            "district": "盐田区",
            "checkin": "2026-12-20",
            "checkout": "2026-12-22",
        })


def test_traffic_filters_origin_and_destination(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.get_traffic({
        "district": "南山区",
        "origin": "深圳湾口岸",
        "destination": "南山科技园",
        "depart_at": "2026-12-20T09:00:00+08:00",
    })

    assert result["source"] == "synthetic"
    assert len(result["routes"]) == 1
    assert result["routes"][0]["duration_min"] == 22


def test_events_filter_window_and_category(conn, settings):
    tools = make_registry(conn, settings)
    result = tools.search_events({
        "district": "南山区",
        "start": "2026-12-20",
        "end": "2026-12-22",
        "category": "展览",
    })

    assert result["count"] == 1
    assert result["events"][0]["id"] == "evt-001"


def test_events_reject_inverted_window(conn, settings):
    tools = make_registry(conn, settings)

    with pytest.raises(ValueError, match="end must be on or after start"):
        tools.search_events({
            "district": "南山区",
            "start": "2026-12-22",
            "end": "2026-12-20",
        })


def test_context_tools_are_idempotent(conn, settings):
    tools = make_registry(conn, settings)
    weather_args = {
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
    }

    assert tools.get_weather(weather_args) == tools.get_weather(weather_args)


def test_new_tool_error_path_through_registry(conn, settings):
    tools = make_registry(conn, settings, faults={"get_weather": "timeout"})
    result = tools.call(ToolCall(id="c1", name="get_weather", arguments={
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
    }))

    assert result.ok is False
    assert "timeout" in (result.error or "")
