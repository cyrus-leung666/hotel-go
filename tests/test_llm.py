from __future__ import annotations

import httpx

from stay_agent.llm import DeepSeekClient, cost_cny


def test_client_defaults_to_deepseek_flash():
    client = DeepSeekClient("test-key")
    assert client.model == "deepseek-flash"


def test_client_disables_thinking_mode(monkeypatch):
    captured: dict = {}

    class FakeResponse:
        status_code = 200
        request = httpx.Request("POST", "https://api.deepseek.com/chat/completions")

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            return {"choices": [{"message": {"content": "ok"}}], "usage": {}}

    class FakeClient:
        def __init__(self, *args, **kwargs) -> None: ...

        def __enter__(self):
            return self

        def __exit__(self, *exc) -> bool:
            return False

        def post(self, url, json=None, headers=None):
            captured["payload"] = json
            return FakeResponse()

    monkeypatch.setattr(httpx, "Client", FakeClient)
    resp = DeepSeekClient("test-key").chat([{"role": "user", "content": "hi"}], [])

    assert resp.content == "ok"
    assert captured["payload"]["model"] == "deepseek-flash"
    assert captured["payload"]["thinking"] == {"type": "disabled"}


def test_cost_cny_uses_flash_peak_prices():
    assert cost_cny(1_000_000, 0) == 2.16
    assert cost_cny(0, 1_000_000) == 8.64
    assert cost_cny(1_000, 1_000) == round(0.00216 + 0.00864, 6)
