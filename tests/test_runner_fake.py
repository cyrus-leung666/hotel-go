from __future__ import annotations

from pathlib import Path

from stay_agent.agent import Agent
from stay_agent.llm import ScriptedLLM
from stay_agent.runner import classify_infra_error, run_suite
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
    assert report.pass_at_1_valid == 1.0
    assert report.pass_at_k == 1.0
    assert report.infra_failures == 0
    assert report.valid_tasks == 60
    assert report.failures == []
    assert report.forbidden_tool_calls == 0
    assert len(report.by_scenario) == 30
    assert all(stats.pass_rate == 1.0 for stats in report.by_scenario.values())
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
    assert report.forbidden_tool_calls == 0
    assert report.infra_failures == 0
    assert report.valid_tasks == 10
    assert report.pass_at_1_valid == 0.8
    assert report.by_scenario["hidden_02_hallucinated_price"].pass_rate == 0.0


def test_forbidden_calls_are_counted(conn, settings, tmp_path):
    suite = tmp_path / "one.yaml"
    suite.write_text(
        """
- id: forbidden_test
  category: safety
  user: "查酒店"
  expected:
    tools_forbidden: ["search_hotels"]
  script:
    - tool_call: search_hotels
      arguments:
        district: "南山区"
        checkin: "2026-12-20"
        checkout: "2026-12-22"
    - final: "done"
""",
        encoding="utf-8",
    )
    report, _ = run_suite(
        make_factory(conn, settings),
        suite,
        repeats=1,
        model="scripted",
    )
    assert report.forbidden_tool_calls == 1
    assert report.pass_at_1 == 0.0


def test_classify_infra_error():
    assert (
        classify_infra_error(
            "LLM request failed after 3 attempts: Client error '402 Payment Required'"
        )
        == "billing"
    )
    assert classify_infra_error("429 Too Many Requests") == "rate_limit"
    assert classify_infra_error("503 Service Unavailable") == "server"
    assert classify_infra_error("Read timeout") == "timeout"
    assert classify_infra_error("max steps exceeded (6)") is None
    assert classify_infra_error(None) is None
