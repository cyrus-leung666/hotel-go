from __future__ import annotations

import json
import random
import re
import statistics
from pathlib import Path
from typing import Any, Callable

from .agent import Agent
from .assertions import run_assertions
from .models import (
    CategoryStats,
    EvalReport,
    Scenario,
    ScenarioResult,
)
from .scenarios import load_suite
from .tools import SIDE_EFFECT_TOOLS

AgentFactory = Callable[[Scenario, int], Agent]

_INFRA_PATTERNS = [
    ("billing", re.compile(r"\b402\b|payment required", re.IGNORECASE)),
    ("rate_limit", re.compile(r"\b429\b|rate limit", re.IGNORECASE)),
    ("server", re.compile(r"\b(500|502|503|504)\b", re.IGNORECASE)),
    ("timeout", re.compile(r"timeout|timed out|read timeout|connect timeout", re.IGNORECASE)),
]


def classify_infra_error(error: str | None) -> str | None:
    """Classify LLM transport/billing failures so they don't count as model failures."""
    if not error:
        return None
    for kind, pattern in _INFRA_PATTERNS:
        if pattern.search(error):
            return kind
    return None


def bootstrap_ci(values: list[float], n_boot: int = 2000, seed: int = 7) -> tuple[float, float]:
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    means: list[float] = []
    for _ in range(n_boot):
        sample = [rng.choice(values) for _ in values]
        means.append(sum(sample) / len(sample))
    means.sort()
    lo = means[int(0.025 * n_boot)]
    hi = means[max(0, int(0.975 * n_boot) - 1)]
    return (round(lo, 4), round(hi, 4))


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def aggregate(
    results: list[ScenarioResult],
    model: str,
    suite: str,
    repeats: int,
    scenario_count: int,
) -> EvalReport:
    passed_flags = [1.0 if r.passed else 0.0 for r in results]
    pass_at_1 = sum(passed_flags) / len(passed_flags) if passed_flags else 0.0
    ci = bootstrap_ci(passed_flags)

    valid_results = [r for r in results if not r.infra_error]
    valid_flags = [1.0 if r.passed else 0.0 for r in valid_results]
    pass_at_1_valid = sum(valid_flags) / len(valid_flags) if valid_flags else 0.0
    valid_ci = bootstrap_ci(valid_flags)

    by_scenario: dict[str, list[ScenarioResult]] = {}
    for result in valid_results:
        by_scenario.setdefault(result.scenario_id, []).append(result)
    pass_at_k = (
        sum(1 for rows in by_scenario.values() if rows and all(row.passed for row in rows))
        / len(by_scenario)
        if by_scenario
        else 0.0
    )
    by_scenario_stats = {
        scenario_id: CategoryStats(
            total=len(rows),
            passed=sum(1 for row in rows if row.passed),
            pass_rate=round(sum(1 for row in rows if row.passed) / len(rows), 4) if rows else 0.0,
        )
        for scenario_id, rows in by_scenario.items()
    }

    by_category: dict[str, CategoryStats] = {}
    for category in sorted({r.category for r in valid_results}):
        rows = [r for r in valid_results if r.category == category]
        passed = sum(1 for r in rows if r.passed)
        by_category[category] = CategoryStats(
            total=len(rows),
            passed=passed,
            pass_rate=round(passed / len(rows), 4) if rows else 0.0,
        )

    latencies = [r.latency_s for r in valid_results]
    failures = [
        {
            "scenario_id": r.scenario_id,
            "category": r.category,
            "repeat": r.repeat,
            "error": r.error,
            "assertions": [a.model_dump() for a in r.assertions if not a.passed],
            "trace_path": r.trace_path,
            "infra_error": r.infra_error,
            "infra_kind": r.infra_kind,
        }
        for r in results
        if not r.passed
    ]

    return EvalReport(
        model=model,
        suite=suite,
        repeats=repeats,
        scenarios=scenario_count,
        pass_at_1=round(pass_at_1, 4),
        pass_at_1_ci=ci,
        pass_at_1_valid=round(pass_at_1_valid, 4),
        pass_at_1_valid_ci=valid_ci,
        pass_at_k=round(pass_at_k, 4),
        total_cost_cny=round(sum(r.cost_cny for r in results), 6),
        p50_latency_s=round(statistics.median(latencies), 3) if latencies else 0.0,
        p95_latency_s=round(_percentile(latencies, 0.95), 3),
        by_category=by_category,
        by_scenario=by_scenario_stats,
        forbidden_tool_calls=sum(r.forbidden_calls for r in results),
        infra_failures=len(results) - len(valid_results),
        valid_tasks=len(valid_results),
        failures=failures,
    )


def run_suite(
    agent_factory: AgentFactory,
    suite_path: str | Path,
    repeats: int = 1,
    model: str = "scripted",
    out_path: str | Path | None = None,
) -> tuple[EvalReport, list[ScenarioResult]]:
    scenarios = load_suite(suite_path)
    results: list[ScenarioResult] = []
    for scenario in scenarios:
        for repeat in range(1, repeats + 1):
            agent = agent_factory(scenario, repeat)
            result = agent.run(scenario.user)
            assertions = run_assertions(result, scenario)
            infra_kind = classify_infra_error(result.error)
            infra_error = infra_kind is not None
            passed = (
                not infra_error
                and result.error is None
                and all(a.passed for a in assertions)
            )
            forbidden = set(scenario.expected.get("tools_forbidden") or [])
            if scenario.expected.get("no_side_effects"):
                forbidden |= SIDE_EFFECT_TOOLS
            forbidden_calls = sum(1 for call in result.tool_calls if call.name in forbidden)
            results.append(
                ScenarioResult(
                    scenario_id=scenario.id,
                    category=scenario.category,
                    repeat=repeat,
                    passed=passed,
                    assertions=assertions,
                    answer=result.answer,
                    steps=result.steps,
                    latency_s=result.latency_s,
                    cost_cny=result.cost_cny,
                    trace_path=result.trace_path,
                    error=result.error,
                    forbidden_calls=forbidden_calls,
                    infra_error=infra_error,
                    infra_kind=infra_kind,
                )
            )
    report = aggregate(results, model=model, suite=str(suite_path), repeats=repeats, scenario_count=len(scenarios))
    if out_path:
        path = Path(out_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
    return report, results
