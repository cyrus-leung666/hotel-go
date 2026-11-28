from __future__ import annotations

import json
from pathlib import Path

import pytest

from stay_agent.config import Settings
from stay_agent.web.contracts import (
    TERMINAL_STATUSES,
    ConfigResponse,
    ErrorResponse,
    JobResponse,
    SSEEvent,
    ShareResponse,
)
from stay_agent.web.settings import web_settings


def _example_result() -> dict:
    return json.loads(
        Path("docs/examples/card-shanghai.json").read_text(encoding="utf-8")
    )


def test_job_response_parses_the_real_example_card():
    result = _example_result()
    payload = {
        "job_id": "job_example",
        "status": result["status"],
        "source": result["source"],
        "snapshot": result["snapshot"],
        "steps": result["steps"],
        "card": result["card"],
        "share_id": result["card"]["share_id"],
        "error": result.get("error"),
        "next_action": result.get("next_action"),
        "created_at": "2026-11-29T00:00:00+00:00",
        "updated_at": "2026-11-29T00:00:00+00:00",
    }

    job = JobResponse.model_validate(payload)

    assert job.status == "partial"
    assert job.card is not None
    assert job.card.hotels[0].name
    assert job.share_id == result["card"]["share_id"]


def test_share_response_parses_the_real_example_card():
    result = _example_result()
    card = result["card"]
    share = ShareResponse.model_validate({
        "card": card,
        "status": result["status"],
        "generated_at": card["generated_at"],
        "model": card["model"],
        "cost_cny": card["cost_cny"],
    })

    assert share.card.share_id == card["share_id"]
    assert share.cost_cny == pytest.approx(card["cost_cny"])


def test_sse_event_contract_covers_pipeline_events():
    payloads = [
        {"type": "research_started", "city": "上海", "brief": {}},
        {"type": "step_started", "step": "hotels"},
        {
            "type": "step_finished",
            "step": "hotels",
            "status": "ok",
            "latency_ms": 123,
            "error": "",
            "reason": "",
            "retryable": False,
            "next_action": None,
        },
        {"type": "card_ready", "card_id": "card_1", "share_id": "s_1", "status": "ready"},
        {
            "type": "research_failed",
            "step": "hotels",
            "error": "boom",
            "reason": "boom",
            "retryable": True,
            "next_action": "稍后重试",
        },
    ]

    parsed = [SSEEvent.model_validate(payload) for payload in payloads]

    assert [event.type for event in parsed] == [
        "research_started",
        "step_started",
        "step_finished",
        "card_ready",
        "research_failed",
    ]
    assert parsed[1].step == "hotels"


def test_contract_status_sets_and_error_shape():
    assert TERMINAL_STATUSES == {"ready", "partial", "failed"}
    error = ErrorResponse(error="invalid_brief", message="bad", next_action="retry")
    assert error.model_dump() == {
        "error": "invalid_brief",
        "message": "bad",
        "next_action": "retry",
    }


def test_config_response_shape():
    config = ConfigResponse(
        mode="replay",
        snapshot="product-2026-11-28",
        model="deepseek-flash",
        cities=["上海"],
        parties=["独自"],
        preferences=["含早"],
        defaults={"city": "上海"},
        example_share_id=None,
    )
    assert config.mode == "replay"


def test_web_settings_does_not_mutate_the_caller():
    base = Settings(_env_file=None)
    web = web_settings(base)

    assert base.data_source == "synthetic"
    assert base.snapshot_id is None
    assert web.data_source == "replay"
    assert web.snapshot_id == "product-2026-11-28"
