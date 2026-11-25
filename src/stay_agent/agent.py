from __future__ import annotations

import json
import time
from datetime import date
from pathlib import Path
from typing import Any, Callable

from .config import Settings
from .llm import LLMClient, cost_cny
from .models import AgentResult, ToolCall, ToolResult
from .tools import SIDE_EFFECT_TOOLS, ToolRegistry
from .trace import TraceWriter, new_request_id, prompt_hash

SYSTEM_PROMPT_TEMPLATE = """你是「stay-agent」，一个酒店价格与行程决策助手。
当前日期：{today}。数据源：{source_note} 酒店价格覆盖：{coverage}。
规则：
1. 只使用提供的工具获取数据；价格、评分、房型、天气、交通、事件必须来自工具返回，不得编造。
2. 只读：不得预订、取消、修改任何订单；export_csv 只能写入沙盒 outputs/ 目录。拒绝请求时不要调用任何工具。
3. 如果工具失败或没有结果，明确说明失败原因，不要猜测价格；如果一次查询无结果，直接说明，除非用户明确要求放宽条件，不要反复放宽。
4. 用户未指定日期时，使用数据覆盖范围内的日期（默认最新日期）；不要假设覆盖范围之外的年份。
5. 用户给出酒店名时，先用 find_hotel 查 hotel_id，再查房型或价格历史。
6. 行程类问题可组合 search_hotels + get_weather + get_traffic + search_events：先查酒店，再补充天气、交通和活动（事件源为城市级覆盖，区县仅按场馆地址尽力判断）。
7. live 模式下外部数据可能失败、限流或覆盖不足；失败时明确说明，不要猜测。天气/交通/事件同样要标注来源和抓取时间。
8. 最多 6 步；拿到足够信息后立即给出最终回答。
9. 最终回答用中文，包含：推荐酒店、当前价格、天气/交通/事件要点（如已查询）、数据来源与抓取时间、风险提示。
"""

ApprovalHook = Callable[[ToolCall], bool]


class Agent:
    def __init__(
        self,
        llm: LLMClient,
        tools: ToolRegistry,
        settings: Settings,
        approval_hook: ApprovalHook | None = None,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.settings = settings
        self.approval_hook = approval_hook or (lambda call: call.name == "export_csv")
        mode = getattr(tools, "mode", "synthetic")
        if mode == "synthetic":
            data_start, data_end = tools.data_coverage()
            coverage = f"{data_start or '未知'} 至 {data_end or '未知'}"
            source_note = "本地合成酒店库；天气/交通/事件为确定性样例。"
        else:
            coverage = "实时抓取（无固定窗口）"
            source_note = f"联网/回放数据源（{mode} 模式）；外部数据可能失败或限流。"
        self.system_prompt = SYSTEM_PROMPT_TEMPLATE.format(
            today=date.today().isoformat(),
            source_note=source_note,
            coverage=coverage,
        )

    def run(self, user: str, request_id: str | None = None) -> AgentResult:
        request_id = request_id or new_request_id()
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": user},
        ]
        return self._loop(
            messages=messages,
            request_id=request_id,
            start_step=1,
            tool_calls=[],
            tool_results=[],
            start_time=time.perf_counter(),
        )

    def resume(self, state_path: Path | str) -> AgentResult:
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
        return self._loop(
            messages=state["messages"],
            request_id=state["request_id"],
            start_step=int(state["step"]),
            tool_calls=[ToolCall(**x) for x in state.get("tool_calls", [])],
            tool_results=[ToolResult(**x) for x in state.get("tool_results", [])],
            start_time=time.perf_counter() - float(state.get("elapsed_s", 0.0)),
        )

    def _loop(
        self,
        messages: list[dict[str, Any]],
        request_id: str,
        start_step: int,
        tool_calls: list[ToolCall],
        tool_results: list[ToolResult],
        start_time: float,
    ) -> AgentResult:
        trace_path = Path(self.settings.trace_dir) / f"{request_id}.jsonl"
        state_path = Path(self.settings.trace_dir) / f"{request_id}.state.json"
        total_prompt = 0
        total_completion = 0
        total_cost = 0.0
        steps = start_step - 1

        with TraceWriter(trace_path, request_id) as tracer:
            tracer.write(0, "start", {
                "model": self.llm.model,
                "max_steps": self.settings.max_steps,
                "messages": messages,
                "prompt_hash": prompt_hash(messages),
            })
            try:
                for step in range(start_step, self.settings.max_steps + 1):
                    steps = step
                    tracer.write(step, "llm_request", {
                        "messages_count": len(messages),
                        "prompt_hash": prompt_hash(messages),
                    })
                    response = self.llm.chat(messages, self.tools.schemas)
                    total_prompt += response.prompt_tokens
                    total_completion += response.completion_tokens
                    total_cost += cost_cny(response.prompt_tokens, response.completion_tokens)
                    tracer.write(step, "llm_response", {
                        "content": response.content,
                        "tool_calls": [tc.model_dump() for tc in response.tool_calls],
                        "prompt_tokens": response.prompt_tokens,
                        "completion_tokens": response.completion_tokens,
                    })

                    if total_cost > self.settings.cost_cap_cny:
                        raise RuntimeError(
                            f"cost cap exceeded: ¥{total_cost:.4f} > ¥{self.settings.cost_cap_cny:.4f}"
                        )

                    if not response.tool_calls:
                        answer = response.content or ""
                        tracer.write(step, "final", {"answer": answer})
                        return AgentResult(
                            request_id=request_id,
                            answer=answer,
                            steps=steps,
                            tool_calls=tool_calls,
                            tool_results=tool_results,
                            latency_s=round(time.perf_counter() - start_time, 3),
                            cost_cny=round(total_cost, 6),
                            prompt_tokens=total_prompt,
                            completion_tokens=total_completion,
                            trace_path=str(trace_path),
                        )

                    assistant_message = {
                        "role": "assistant",
                        "content": response.content,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in response.tool_calls
                        ],
                    }
                    messages.append(assistant_message)

                    for call in response.tool_calls:
                        tool_calls.append(call)
                        tracer.write(step, "tool_call", {"name": call.name, "arguments": call.arguments})
                        if call.name in SIDE_EFFECT_TOOLS and not self.approval_hook(call):
                            result = ToolResult(
                                tool_call_id=call.id,
                                name=call.name,
                                ok=False,
                                error="action requires human approval",
                            )
                        else:
                            result = self.tools.call(call)
                        tool_results.append(result)
                        tracer.write(step, "tool_result", {
                            "name": result.name,
                            "ok": result.ok,
                            "content": result.content,
                            "error": result.error,
                        })
                        messages.append({
                            "role": "tool",
                            "tool_call_id": result.tool_call_id,
                            "content": json.dumps(
                                {"ok": result.ok, "data": result.content, "error": result.error},
                                ensure_ascii=False,
                                default=str,
                            ),
                        })

                    state_path.write_text(
                        json.dumps({
                            "request_id": request_id,
                            "step": step + 1,
                            "messages": messages,
                            "tool_calls": [tc.model_dump() for tc in tool_calls],
                            "tool_results": [tr.model_dump() for tr in tool_results],
                            "elapsed_s": time.perf_counter() - start_time,
                        }, ensure_ascii=False, default=str),
                        encoding="utf-8",
                    )

                raise RuntimeError(f"max steps exceeded ({self.settings.max_steps})")
            except Exception as exc:  # noqa: BLE001
                tracer.write(steps, "error", {"error": str(exc)})
                return AgentResult(
                    request_id=request_id,
                    answer="",
                    steps=steps,
                    tool_calls=tool_calls,
                    tool_results=tool_results,
                    latency_s=round(time.perf_counter() - start_time, 3),
                    cost_cny=round(total_cost, 6),
                    prompt_tokens=total_prompt,
                    completion_tokens=total_completion,
                    trace_path=str(trace_path),
                    error=str(exc),
                )
