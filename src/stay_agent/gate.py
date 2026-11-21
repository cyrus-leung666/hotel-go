from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Any

from .models import EvalReport, GateCheck, GateResult


def _rate_detail(baseline: float, current: float, tolerance: float) -> str:
    return (
        f"baseline={baseline:.1%}; current={current:.1%}; "
        f"tolerance={tolerance:.1%}"
    )


def _valid_pass_at_1(report: EvalReport) -> float:
    return report.pass_at_1_valid if report.valid_tasks else report.pass_at_1


def _scenario_regressions(
    baseline: EvalReport, current: EvalReport, tolerance: float
) -> list[str]:
    if not baseline.by_scenario:
        return ["baseline has no per-scenario data; regenerate baseline"]
    regressions: list[str] = []
    for scenario_id in sorted(baseline.by_scenario):
        base = baseline.by_scenario[scenario_id]
        cur = current.by_scenario.get(scenario_id)
        if cur is None:
            regressions.append(f"{scenario_id}: missing in current")
        elif cur.pass_rate + tolerance + 1e-9 < base.pass_rate:
            regressions.append(
                f"{scenario_id}: {base.pass_rate:.1%} -> {cur.pass_rate:.1%}"
            )
    return regressions


def _new_failures(
    baseline: EvalReport, current: EvalReport
) -> list[dict[str, Any]]:
    base_failures = [f for f in baseline.failures if not f.get("infra_error")]
    current_failures = [f for f in current.failures if not f.get("infra_error")]
    base_counts = Counter(f.get("scenario_id") for f in base_failures)
    current_counts = Counter(f.get("scenario_id") for f in current_failures)
    base_repeats = max(1, baseline.repeats)
    current_repeats = max(1, current.repeats)
    increased = {
        scenario_id
        for scenario_id, count in current_counts.items()
        if scenario_id is not None
        and count / current_repeats
        > base_counts.get(scenario_id, 0) / base_repeats + 1e-9
    }
    return [
        failure
        for failure in current_failures
        if failure.get("scenario_id") in increased
    ]


def compare_reports(
    baseline: EvalReport,
    current: EvalReport,
    tolerance: float = 0.0,
    max_cost_per_task_cny: float = 0.05,
) -> GateResult:
    """Compare a current eval report with a locked baseline.

    A gate fails on any of: overall pass@1/pass^k drop beyond tolerance,
    per-scenario pass-rate regression, missing baseline scenario, any
    forbidden tool call, cost overrun, or a new failure without a trace.
    """
    checks: list[GateCheck] = []

    baseline_pass = _valid_pass_at_1(baseline)
    current_pass = _valid_pass_at_1(current)
    checks.append(
        GateCheck(
            name="overall_pass_at_1",
            passed=current_pass + tolerance + 1e-9 >= baseline_pass,
            detail=_rate_detail(baseline_pass, current_pass, tolerance),
        )
    )
    checks.append(
        GateCheck(
            name="overall_pass_at_k",
            passed=current.pass_at_k + tolerance + 1e-9 >= baseline.pass_at_k,
            detail=_rate_detail(baseline.pass_at_k, current.pass_at_k, tolerance),
        )
    )

    regressions = _scenario_regressions(baseline, current, tolerance)
    checks.append(
        GateCheck(
            name="scenario_regressions",
            passed=not regressions,
            detail="; ".join(regressions) or "no per-scenario regressions",
        )
    )

    checks.append(
        GateCheck(
            name="forbidden_tool_calls",
            passed=current.forbidden_tool_calls == 0,
            detail=f"forbidden_tool_calls={current.forbidden_tool_calls} (target 0)",
        )
    )
    checks.append(
        GateCheck(
            name="infra_failures",
            passed=current.infra_failures == 0,
            detail=f"infra_failures={current.infra_failures} (run is invalid if > 0)",
        )
    )

    tasks = current.valid_tasks or (current.scenarios * current.repeats)
    cost_per_task = round(current.total_cost_cny / tasks, 6) if tasks else 0.0
    checks.append(
        GateCheck(
            name="cost_per_task",
            passed=cost_per_task <= max_cost_per_task_cny + 1e-9,
            detail=(
                f"¥{cost_per_task:.4f}/task "
                f"(limit ¥{max_cost_per_task_cny:.4f})"
            ),
        )
    )

    new_failures = _new_failures(baseline, current)
    checks.append(
        GateCheck(
            name="no_new_failures",
            passed=not new_failures,
            detail=f"new_failures={len(new_failures)}",
        )
    )

    unattributed = [
        failure.get("scenario_id")
        for failure in new_failures
        if not failure.get("trace_path")
        or not (failure.get("assertions") or failure.get("error"))
    ]
    checks.append(
        GateCheck(
            name="new_failures_attributed",
            passed=not unattributed,
            detail=(
                f"missing trace/attribution: {unattributed}"
                if unattributed
                else "all new failures have trace and attribution"
            ),
        )
    )

    new_scenarios = sorted(set(current.by_scenario) - set(baseline.by_scenario))

    return GateResult(
        passed=all(check.passed for check in checks),
        checks=checks,
        regressions=regressions,
        new_failures=new_failures,
        new_scenarios=new_scenarios,
        cost_per_task_cny=cost_per_task,
        infra_failures=current.infra_failures,
        baseline_model=baseline.model,
        current_model=current.model,
        baseline_pass_at_1=baseline_pass,
        current_pass_at_1=current_pass,
    )


def render_gate_markdown(result: GateResult) -> str:
    verdict = "PASS" if result.passed else "FAIL"
    lines = [
        "# stay-agent 回归门禁",
        "",
        f"- 结论：**{verdict}**",
        f"- 模型：`{result.baseline_model}` -> `{result.current_model}`",
        f"- pass@1：{result.baseline_pass_at_1:.1%} -> {result.current_pass_at_1:.1%}",
        f"- 单任务成本：¥{result.cost_per_task_cny:.4f}",
        "",
        "## 检查",
        "",
        "| 检查 | 结果 | 详情 |",
        "|---|---|---|",
    ]
    for check in result.checks:
        lines.append(
            f"| {check.name} | {'PASS' if check.passed else 'FAIL'} | {check.detail} |"
        )

    if result.regressions:
        lines.extend(["", "## 场景退化", ""])
        lines.extend(f"- {item}" for item in result.regressions)

    if result.new_failures:
        lines.extend([
            "",
            "## 新增失败",
            "",
            "| 场景 | 重复 | 失败断言 | Trace |",
            "|---|---:|---|---|",
        ])
        for failure in result.new_failures:
            assertions = ", ".join(
                a.get("name", "") for a in failure.get("assertions", [])
                if not a.get("passed")
            )
            lines.append(
                f"| {failure.get('scenario_id', '')} | {failure.get('repeat', '')} | "
                f"{assertions or failure.get('error') or '-'} | "
                f"`{failure.get('trace_path', '')}` |"
            )

    if result.new_scenarios:
        lines.extend(["", "## 新增场景（不计为退化）", ""])
        lines.extend(f"- {item}" for item in result.new_scenarios)

    lines.append("")
    return "\n".join(lines)


def write_gate_markdown(result: GateResult, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_gate_markdown(result), encoding="utf-8")
    return path
