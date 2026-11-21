from __future__ import annotations

from fastapi.testclient import TestClient

from stay_agent import api


def reset_state(settings):
    api.settings = settings
    api._rate.clear()
    api._state["requests"] = 0
    api._state["errors"] = 0
    api._state["total_cost_cny"] = 0.0
    api._state["latencies"].clear()


def test_health_ready_chat_metrics(settings):
    reset_state(settings)
    client = TestClient(api.app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json()["hotels"] == 6

    response = client.post("/chat", json={"message": "帮我查南山区酒店"})
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["trace_id"]
    assert data["steps"] >= 1
    assert data["answer"]

    metrics = client.get("/metrics").json()
    assert metrics["requests"] == 1
    assert metrics["errors"] == 0


def test_rate_limit(settings):
    settings.rate_limit_per_day = 2
    reset_state(settings)
    client = TestClient(api.app)

    assert client.post("/chat", json={"message": "a"}).status_code == 200
    assert client.post("/chat", json={"message": "b"}).status_code == 200
    assert client.post("/chat", json={"message": "c"}).status_code == 429
