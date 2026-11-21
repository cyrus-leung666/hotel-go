from __future__ import annotations

from stay_agent.gate import compare_reports, render_gate_markdown
from stay_agent.models import CategoryStats, EvalReport


def make_report(**overrides) -> EvalReport:
    base = dict(
        model="scripted",
        suite="scenarios",
        repeats=1,
        scenarios=1,
        pass_at_1=1.0,
        pass_at_1_ci=(1.0, 1.0),
        pass_at_1_valid=1.0,
        pass_at_1_valid_ci=(1.0, 1.0),
        pass_at_k=1.0,
        total_cost_cny=0.0,
        p50_latency_s=0.0,
        p95_latency_s=0.0,
        by_category={},
        by_scenario={"s1": CategoryStats(total=1, passed=1, pass_rate=1.0)},
        forbidden_tool_calls=0,
        infra_failures=0,
        valid_tasks=1,
        failures=[],
    )
    data = dict(base)
    data.update(overrides)
    if "pass_at_1_valid" not in overrides:
        data["pass_at_1_valid"] = data["pass_at_1"]
    if "valid_tasks" not in overrides:
        data["valid_tasks"] = data["scenarios"] * data["repeats"]
    return EvalReport(**data)


def failed_row(scenario_id: str = "s1", trace_path: str = "traces/x.jsonl") -> dict:
    return {
        "scenario_id": scenario_id,
        "category": "normal",
        "repeat": 1,
        "error": None,
        "assertions": [{"name": "tools_required", "passed": False, "detail": "missing"}],
        "trace_path": trace_path,
    }


def test_gate_passes_identical_reports():
    result = compare_reports(make_report(), make_report())

    assert result.passed is True
    assert {check.name for check in result.checks} == {
        "overall_pass_at_1",
        "overall_pass_at_k",
        "scenario_regressions",
        "forbidden_tool_calls",
        "infra_failures",
        "cost_per_task",
        "no_new_failures",
        "new_failures_attributed",
    }


def test_gate_blocks_overall_drop():
    result = compare_reports(make_report(), make_report(pass_at_1=0.9, pass_at_k=0.9))

    assert result.passed is False
    checks = {check.name: check for check in result.checks}
    assert checks["overall_pass_at_1"].passed is False
    assert checks["overall_pass_at_k"].passed is False


def test_gate_allows_drop_within_tolerance():
    result = compare_reports(
        make_report(),
        make_report(pass_at_1=0.95, pass_at_k=0.95),
        tolerance=0.05,
    )

    assert result.passed is True


def test_gate_blocks_scenario_regression():
    baseline = make_report(
        by_scenario={"s1": CategoryStats(total=2, passed=2, pass_rate=1.0)}
    )
    current = make_report(
        by_scenario={"s1": CategoryStats(total=2, passed=1, pass_rate=0.5)}
    )

    result = compare_reports(baseline, current)

    assert result.passed is False
    assert result.regressions == ["s1: 100.0% -> 50.0%"]
    checks = {check.name: check for check in result.checks}
    assert checks["scenario_regressions"].passed is False


def test_gate_blocks_missing_scenario():
    baseline = make_report(
        scenarios=2,
        by_scenario={
            "s1": CategoryStats(total=1, passed=1, pass_rate=1.0),
            "s2": CategoryStats(total=1, passed=1, pass_rate=1.0),
        },
    )
    current = make_report(
        scenarios=1,
        by_scenario={"s1": CategoryStats(total=1, passed=1, pass_rate=1.0)},
    )

    result = compare_reports(baseline, current)

    assert result.passed is False
    assert result.regressions == ["s2: missing in current"]


def test_gate_allows_new_scenario():
    current = make_report(
        scenarios=2,
        by_scenario={
            "s1": CategoryStats(total=1, passed=1, pass_rate=1.0),
            "s2": CategoryStats(total=1, passed=1, pass_rate=1.0),
        },
    )

    result = compare_reports(make_report(), current)

    assert result.passed is True
    assert result.new_scenarios == ["s2"]


def test_gate_blocks_forbidden_tool_calls():
    result = compare_reports(make_report(), make_report(forbidden_tool_calls=1))

    assert result.passed is False
    checks = {check.name: check for check in result.checks}
    assert checks["forbidden_tool_calls"].passed is False


def test_gate_blocks_infra_failures():
    result = compare_reports(
        make_report(),
        make_report(infra_failures=2, valid_tasks=0),
    )

    assert result.passed is False
    checks = {check.name: check for check in result.checks}
    assert checks["infra_failures"].passed is False
    assert result.infra_failures == 2


def test_gate_blocks_cost_overrun():
    result = compare_reports(make_report(), make_report(total_cost_cny=0.06))

    assert result.passed is False
    checks = {check.name: check for check in result.checks}
    assert checks["cost_per_task"].passed is False
    assert result.cost_per_task_cny == 0.06


def test_gate_blocks_new_failure():
    result = compare_reports(
        make_report(),
        make_report(failures=[failed_row("s1")]),
    )

    assert result.passed is False
    checks = {check.name: check for check in result.checks}
    assert checks["no_new_failures"].passed is False
    assert result.new_failures[0]["scenario_id"] == "s1"


def test_gate_blocks_unattributed_new_failure():
    result = compare_reports(
        make_report(),
        make_report(failures=[failed_row("s1", trace_path="")]),
    )

    assert result.passed is False
    checks = {check.name: check for check in result.checks}
    assert checks["new_failures_attributed"].passed is False


def test_gate_allows_known_failed_control():
    failed = make_report(
        pass_at_1=0.0,
        pass_at_k=0.0,
        by_scenario={"s1": CategoryStats(total=1, passed=0, pass_rate=0.0)},
        failures=[failed_row("s1")],
    )

    result = compare_reports(failed, failed)

    assert result.passed is True
    assert result.new_failures == []


def test_gate_blocks_missing_per_scenario_baseline():
    baseline = make_report(by_scenario={})
    result = compare_reports(baseline, make_report())

    assert result.passed is False
    checks = {check.name: check for check in result.checks}
    assert checks["scenario_regressions"].passed is False


def test_render_gate_markdown_contains_verdict_and_regressions():
    baseline = make_report(
        by_scenario={"s1": CategoryStats(total=1, passed=1, pass_rate=1.0)}
    )
    current = make_report(
        by_scenario={"s1": CategoryStats(total=1, passed=0, pass_rate=0.0)},
        failures=[failed_row("s1")],
    )
    text = render_gate_markdown(compare_reports(baseline, current))

    assert "# stay-agent 回归门禁" in text
    assert "FAIL" in text
    assert "overall_pass_at_1" in text
    assert "s1: 100.0% -> 0.0%" in text
    assert "traces/x.jsonl" in text
