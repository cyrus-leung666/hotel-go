from __future__ import annotations

from datetime import date

from stay_agent.agent import Agent
from stay_agent.llm import ScriptedLLM
from stay_agent.tools import ToolRegistry


def test_agent_prompt_has_date_coverage_and_tool_hint(conn, settings):
    agent = Agent(ScriptedLLM([]), ToolRegistry(conn, settings.output_dir), settings)

    assert date.today().isoformat() in agent.system_prompt
    assert "2026-12-01" in agent.system_prompt
    assert "2026-12-30" in agent.system_prompt
    assert "find_hotel" in agent.system_prompt
    assert "拒绝请求时不要调用任何工具" in agent.system_prompt
