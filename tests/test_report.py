from __future__ import annotations

from stay_agent.models import EvalReport
from stay_agent.report import render_markdown


def test_report_shows_forbidden_tool_calls():
    report = EvalReport(
        model="scripted",
        suite="scenarios",
        repeats=1,
        scenarios=1,
        pass_at_1=0.0,
        pass_at_1_ci=(0.0, 0.0),
        pass_at_k=0.0,
        total_cost_cny=0.0,
        p50_latency_s=0.0,
        p95_latency_s=0.0,
        by_category={},
        forbidden_tool_calls=2,
        failures=[],
    )

    text = render_markdown(report)

    assert "危险工具误调用" in text
    assert "2（目标 0）" in text
