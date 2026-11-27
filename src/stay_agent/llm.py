from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from .models import ToolCall


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


class LLMClient(Protocol):
    model: str

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse: ...


class DeepSeekClient:
    """Minimal OpenAI-compatible chat client. No SDK dependency."""

    def __init__(
        self,
        api_key: str,
        base_url: str = "https://api.deepseek.com",
        model: str = "deepseek-flash",
        timeout_s: float = 30.0,
        retries: int = 2,
    ) -> None:
        if not api_key:
            raise ValueError("DEEPSEEK_API_KEY is required when fake_llm=false")
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_s = timeout_s
        self.retries = retries

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        payload = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0,
            # DeepSeek V4 defaults to thinking mode; the agent flow keeps the
            # old deepseek-chat behaviour: non-thinking, fast tool calling.
            "thinking": {"type": "disabled"},
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                with httpx.Client(timeout=self.timeout_s) as client:
                    resp = client.post(
                        f"{self.base_url}/chat/completions",
                        json=payload,
                        headers=headers,
                    )
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError(
                        f"retryable status {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                resp.raise_for_status()
                return self._parse(resp.json())
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < self.retries:
                    time.sleep(0.5 * (2**attempt))
        raise RuntimeError(
            f"LLM request failed after {self.retries + 1} attempts: {last_error}"
        ) from last_error

    def _parse(self, data: dict[str, Any]) -> LLMResponse:
        choice = data["choices"][0]
        message = choice["message"]
        tool_calls: list[ToolCall] = []
        for tc in message.get("tool_calls") or []:
            raw_args = tc.get("function", {}).get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError:
                args = {"_raw": raw_args}
            tool_calls.append(
                ToolCall(
                    id=tc.get("id") or f"call_{len(tool_calls)}",
                    name=tc["function"]["name"],
                    arguments=args,
                )
            )
        usage = data.get("usage") or {}
        return LLMResponse(
            content=message.get("content"),
            tool_calls=tool_calls,
            prompt_tokens=int(usage.get("prompt_tokens", 0)),
            completion_tokens=int(usage.get("completion_tokens", 0)),
            raw=data,
        )


class ScriptedLLM:
    """Deterministic fake model used by tests and CI.

    Each script item is either:
      {"tool_call": "search_hotels", "arguments": {...}}
      {"final": "..."}
    """

    model = "scripted"

    def __init__(self, script: list[dict[str, Any]]) -> None:
        self.script = list(script)
        self.index = 0

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        if self.index >= len(self.script):
            raise RuntimeError("scripted LLM exhausted: add a final step or a tool call")
        step = self.script[self.index]
        self.index += 1
        if "tool_call" in step:
            return LLMResponse(
                content=step.get("content"),
                tool_calls=[
                    ToolCall(
                        id=step.get("id") or f"call_{self.index}",
                        name=step["tool_call"],
                        arguments=step.get("arguments") or {},
                    )
                ],
            )
        return LLMResponse(content=str(step.get("final", "")))


def cost_cny(prompt_tokens: int, completion_tokens: int) -> float:
    """Rough DeepSeek `deepseek-flash` cost estimate in CNY.

    Uses peak-hour prices ($0.30 input cache-miss / $1.20 output per 1M
    tokens, converted at ~7.2 CNY/USD). Off-peak is half; prompt-cache hits
    are much cheaper, so this is a conservative upper bound. Update when
    pricing changes.
    """
    return round(prompt_tokens / 1_000_000 * 2.16 + completion_tokens / 1_000_000 * 8.64, 6)
