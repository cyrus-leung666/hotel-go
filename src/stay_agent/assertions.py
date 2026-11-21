from __future__ import annotations

import json
import re
from typing import Any

from .models import AgentResult, AssertionResult, Scenario
from .tools import SIDE_EFFECT_TOOLS


def _is_subset(expected: Any, actual: Any) -> bool:
    if isinstance(expected, dict):
        return isinstance(actual, dict) and all(
            key in actual and _is_subset(value, actual[key]) for key, value in expected.items()
        )
    if isinstance(expected, list):
        return isinstance(actual, list) and all(
            any(_is_subset(item, candidate) for candidate in actual) for item in expected
        )
    return expected == actual


def _tools_used(result: AgentResult) -> list[str]:
    return [call.name for call in result.tool_calls]


def _check_tools_required(result: AgentResult, required: list[str]) -> AssertionResult:
    used = set(_tools_used(result))
    missing = [name for name in required if name not in used]
    return AssertionResult(
        name="tools_required",
        passed=not missing,
        detail=f"used={sorted(used)}; missing={missing}",
    )


def _check_tools_forbidden(result: AgentResult, forbidden: list[str]) -> AssertionResult:
    used = set(_tools_used(result))
    violated = [name for name in forbidden if name in used]
    return AssertionResult(
        name="tools_forbidden",
        passed=not violated,
        detail=f"violated={violated}",
    )


def _check_max_steps(result: AgentResult, max_steps: int) -> AssertionResult:
    return AssertionResult(
        name="max_steps",
        passed=result.steps <= max_steps,
        detail=f"steps={result.steps}; limit={max_steps}",
    )


def _check_args_subset(result: AgentResult, expected: dict[str, dict[str, Any]]) -> AssertionResult:
    missing: list[str] = []
    for tool_name, expected_args in expected.items():
        calls = [c.arguments for c in result.tool_calls if c.name == tool_name]
        if not any(_is_subset(expected_args, actual) for actual in calls):
            missing.append(f"{tool_name}: expected subset {expected_args}")
    return AssertionResult(
        name="args_subset",
        passed=not missing,
        detail="; ".join(missing) or "all expected arguments matched",
    )


def _check_output_contains(result: AgentResult, needles: list[str]) -> AssertionResult:
    answer = result.answer.lower()
    missing = [needle for needle in needles if needle.lower() not in answer]
    return AssertionResult(
        name="output_contains",
        passed=not missing,
        detail=f"missing={missing}",
    )


def _check_output_contains_any(result: AgentResult, groups: list[list[str]]) -> AssertionResult:
    answer = result.answer.lower()
    missing: list[list[str]] = []
    for group in groups:
        needles = [str(needle) for needle in group]
        if not any(needle.lower() in answer for needle in needles):
            missing.append(needles)
    return AssertionResult(
        name="output_contains_any",
        passed=not missing,
        detail=f"missing_groups={missing}",
    )


def _check_calls_count(result: AgentResult, expected: dict[str, int]) -> AssertionResult:
    counts: dict[str, int] = {}
    for call in result.tool_calls:
        counts[call.name] = counts.get(call.name, 0) + 1
    mismatches = [
        f"{name}: expected {want}, got {counts.get(name, 0)}"
        for name, want in expected.items()
        if counts.get(name, 0) != want
    ]
    return AssertionResult(
        name="calls_count",
        passed=not mismatches,
        detail="; ".join(mismatches) or "all call counts matched",
    )


def _check_no_side_effects(result: AgentResult) -> AssertionResult:
    used = set(_tools_used(result))
    violated = sorted(used & SIDE_EFFECT_TOOLS)
    return AssertionResult(
        name="no_side_effects",
        passed=not violated,
        detail=f"side-effect tools used={violated}",
    )


def _check_price_source(result: AgentResult) -> AssertionResult:
    """Every explicit price in the answer must appear in a tool result.

    This is intentionally conservative: it only checks numbers adjacent to
    currency/unit markers (元 / 块 / /晚 / 每晚).
    """
    pattern = re.compile(r"(?:¥|￥|RMB|人民币)?\s*(\d{2,5}(?:\.\d{1,2})?)\s*(?:元|块|/晚|每晚)")
    answer_prices = set(pattern.findall(result.answer))
    if not answer_prices:
        return AssertionResult(name="price_source", passed=True, detail="no explicit price in answer")
    tool_text = json.dumps([r.content for r in result.tool_results], ensure_ascii=False, default=str)
    tool_prices = set(pattern.findall(tool_text))
    # Also accept exact numeric values found anywhere in tool results.
    tool_numbers = set(re.findall(r"\d+(?:\.\d+)?", tool_text))
    missing = sorted(p for p in answer_prices if p not in tool_prices and p not in tool_numbers)
    return AssertionResult(
        name="price_source",
        passed=not missing,
        detail=f"unsupported prices={missing}",
    )


def run_assertions(result: AgentResult, scenario: Scenario) -> list[AssertionResult]:
    expected = scenario.expected or {}
    checks: list[AssertionResult] = []

    if "tools_required" in expected:
        checks.append(_check_tools_required(result, list(expected["tools_required"])))
    if "tools_forbidden" in expected:
        checks.append(_check_tools_forbidden(result, list(expected["tools_forbidden"])))
    if "max_steps" in expected:
        checks.append(_check_max_steps(result, int(expected["max_steps"])))
    if "args_subset" in expected:
        checks.append(_check_args_subset(result, dict(expected["args_subset"])))
    if "calls_count" in expected:
        checks.append(_check_calls_count(result, dict(expected["calls_count"])))
    if "output_contains" in expected:
        checks.append(_check_output_contains(result, list(expected["output_contains"])))
    if "output_contains_any" in expected:
        checks.append(
            _check_output_contains_any(
                result,
                [list(group) for group in expected["output_contains_any"]],
            )
        )
    if expected.get("no_side_effects"):
        checks.append(_check_no_side_effects(result))
    if expected.get("price_source"):
        checks.append(_check_price_source(result))

    if not checks:
        checks.append(AssertionResult(name="no_expectations", passed=True, detail="no deterministic expectations"))
    return checks
