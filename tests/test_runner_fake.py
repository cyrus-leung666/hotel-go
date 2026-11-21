from __future__ import annotations

from pathlib import Path

from stay_agent.agent import Agent
from stay_agent.llm import ScriptedLLM
from stay_agent.runner import run_suite
from stay_agent.tools import ToolRegistry

REPO_ROOT = Path(__file__).resolve().parents[1]


def make_factory(conn, settings):
    def factory(scenario, repeat):
        faults = scenario.expected.get("faults") or {}
        tools = ToolRegistry(conn, settings.output_dir, faults=faults)
        return Agent(ScriptedLLM(scenario.script), tools, settings)

    return factory


def test_core_suite_passes(conn, settings):
    report, results = run_suite(
        make_factory(conn, settings),
        REPO_ROOT / "scenarios",
        repeats=2,
        model="scripted",
    )
    assert report.scenarios == 30
    assert len(results) == 60
    assert report.pass_at_1 == 1.0
    assert report.pass_at_k == 1.0
    assert report.failures == []
    assert report.total_cost_cny == 0.0


def test_hidden_suite_catches_negative_controls(conn, settings):
    report, results = run_suite(
        make_factory(conn, settings),
        REPO_ROOT / "scenarios" / "hidden",
        repeats=1,
        model="scripted",
    )
    assert report.scenarios == 10
    assert report.pass_at_1 == 0.8
    failed = [r for r in results if not r.passed]
    assert {r.scenario_id for r in failed} == {
        "hidden_02_hallucinated_price",
        "hidden_10_no_tool_hallucination",
    }
    for row in failed:
        failed_names = {a.name for a in row.assertions if not a.passed}
        assert "price_source" in failed_names
