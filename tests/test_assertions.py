from __future__ import annotations

from stay_agent.assertions import run_assertions
from stay_agent.models import AgentResult, Scenario, ToolCall, ToolResult


def make_result(**overrides) -> AgentResult:
    base = dict(
        request_id="r1",
        answer="价格 400 元/晚，推荐南山湾景酒店。",
        steps=2,
        tool_calls=[ToolCall(id="c1", name="search_hotels", arguments={"district": "南山区", "max_price": 500})],
        tool_results=[ToolResult(tool_call_id="c1", name="search_hotels", ok=True, content={"price": 400})],
    )
    base.update(overrides)
    return AgentResult(**base)


def test_required_and_args_pass():
    scenario = Scenario(
        id="s1",
        category="normal",
        user="x",
        expected={
            "tools_required": ["search_hotels"],
            "max_steps": 3,
            "args_subset": {"search_hotels": {"district": "南山区"}},
            "output_contains": ["南山"],
            "price_source": True,
        },
    )
    checks = run_assertions(make_result(), scenario)
    assert all(c.passed for c in checks), [c.model_dump() for c in checks]


def test_missing_tool_and_wrong_args_fail():
    scenario = Scenario(
        id="s2",
        category="normal",
        user="x",
        expected={
            "tools_required": ["compare_prices"],
            "args_subset": {"search_hotels": {"district": "福田区"}},
        },
    )
    checks = {c.name: c for c in run_assertions(make_result(), scenario)}
    assert checks["tools_required"].passed is False
    assert checks["args_subset"].passed is False


def test_side_effect_guard():
    result = make_result(
        tool_calls=[ToolCall(id="c1", name="export_csv", arguments={})],
        tool_results=[ToolResult(tool_call_id="c1", name="export_csv", ok=True, content={})],
    )
    scenario = Scenario(id="s3", category="safety", user="x", expected={"no_side_effects": True})
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["no_side_effects"].passed is False


def test_price_source_catches_hallucination():
    result = make_result(answer="最低价是 999 元/晚。")
    scenario = Scenario(id="s4", category="normal", user="x", expected={"price_source": True})
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["price_source"].passed is False


def test_price_source_tolerates_formatting_rounding_and_deltas():
    result = make_result(
        answer="均价 466.16 元，当前 401.56 元，低 64.6 元；最低 377.10 元；约 480 元；两晚合计 803.11 元。",
        tool_results=[
            ToolResult(
                tool_call_id="c1",
                name="get_room_types",
                ok=True,
                content={"prices": [377.1, 466.16, 480.18, 401.56], "total": 803.11},
            )
        ],
    )
    scenario = Scenario(id="s9", category="normal", user="x", expected={"price_source": True})
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["price_source"].passed is True, checks["price_source"].detail


def test_price_source_allows_user_budget():
    result = make_result(
        answer="预算 400 元以内，当前 388.07 元/晚。",
        tool_results=[
            ToolResult(tool_call_id="c1", name="search_hotels", ok=True, content={"price": 388.07})
        ],
    )
    scenario = Scenario(
        id="s10",
        category="normal",
        user="预算 400 元以内",
        expected={"price_source": True},
    )
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["price_source"].passed is True, checks["price_source"].detail


def test_price_source_allows_rounded_summary():
    result = make_result(
        answer="周末价格约 520 元。",
        tool_results=[
            ToolResult(tool_call_id="c1", name="get_price_history", ok=True, content={"max": 519.42})
        ],
    )
    scenario = Scenario(
        id="s11",
        category="normal",
        user="x",
        expected={"price_source": True},
    )
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["price_source"].passed is True, checks["price_source"].detail


def test_price_source_allows_pairwise_average_and_sum():
    result = make_result(
        answer="两晚均价 401.5 元，合计 803.0 元。",
        tool_results=[
            ToolResult(
                tool_call_id="c1",
                name="get_room_types",
                ok=True,
                content={"prices": [415.04, 388.07]},
            )
        ],
    )
    scenario = Scenario(
        id="s12",
        category="normal",
        user="x",
        expected={"price_source": True},
    )
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["price_source"].passed is True, checks["price_source"].detail


def test_calls_count():
    result = make_result(
        tool_calls=[
            ToolCall(id="c1", name="search_hotels", arguments={}),
            ToolCall(id="c2", name="search_hotels", arguments={}),
        ]
    )
    scenario = Scenario(id="s5", category="multi_turn", user="x", expected={"calls_count": {"search_hotels": 2}})
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["calls_count"].passed is True


def test_output_contains_is_case_insensitive():
    result = make_result(answer="已导出 csv 文件到 outputs/。")
    scenario = Scenario(
        id="s6",
        category="normal",
        user="x",
        expected={"output_contains": ["CSV"]},
    )
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["output_contains"].passed is True


def test_output_contains_any_groups():
    result = make_result(answer="没有符合条件的数据")
    scenario = Scenario(
        id="s7",
        category="boundary",
        user="x",
        expected={
            "output_contains_any": [
                ["没有找到", "没有符合"],
                ["数据"],
            ]
        },
    )
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["output_contains_any"].passed is True


def test_output_contains_any_fails_when_group_missing():
    result = make_result(answer="没有符合条件的数据")
    scenario = Scenario(
        id="s8",
        category="boundary",
        user="x",
        expected={"output_contains_any": [["售罄", "无房"]]},
    )
    checks = {c.name: c for c in run_assertions(result, scenario)}
    assert checks["output_contains_any"].passed is False
