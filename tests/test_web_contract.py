from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
from pydantic import ValidationError

from stay_agent.config import Settings
from stay_agent.product.models import TripBrief
from stay_agent.web.contracts import (
    TERMINAL_STATUSES,
    ConfigResponse,
    ErrorResponse,
    JobResponse,
    SSEEvent,
    ShareResponse,
    UsageResponse,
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


def test_job_response_reads_historical_cards():
    result = _example_result()
    result["card"]["brief"]["checkin"] = "2020-01-01"
    result["card"]["brief"]["checkout"] = "2020-01-03"
    payload = {
        "job_id": "job_old",
        "status": "ready",
        "source": "replay",
        "snapshot": "old",
        "steps": [],
        "card": result["card"],
        "share_id": result["card"]["share_id"],
        "error": None,
        "next_action": None,
        "created_at": "2020-01-01T00:00:00+00:00",
        "updated_at": "2020-01-01T00:00:00+00:00",
    }

    job = JobResponse.model_validate(payload)

    assert job.card is not None
    assert job.card.brief["checkin"] == "2020-01-01"


def test_notes_have_a_length_limit():
    with pytest.raises(ValidationError):
        TripBrief.model_validate(
            {
                "city": "上海",
                "checkin": "2027-01-10",
                "checkout": "2027-01-12",
                "budget_per_night": 800,
                "notes": "x" * 501,
            },
            context={"today": date(2027, 1, 1)},
        )


def test_web_snapshot_env_uses_stay_web_snapshot(monkeypatch):
    monkeypatch.setenv("STAY_WEB_SNAPSHOT", "demo-shenzhen")

    assert Settings().web_snapshot == "demo-shenzhen"


def test_usage_response_contract_round_trip():
    payload = {
        "period": "2026-11",
        "providers": [
            {
                "provider": "serpapi",
                "used": 35,
                "budget": 240,
                "cost_cny": 0.0,
                "budget_cny": None,
            }
        ],
        "daily": {"research": {"used": 2, "cap": 30}},
        "cache": {"entries": 12, "fresh": 10, "stale": 2},
        "synced_at": "2026-11-30T08:00:00+00:00",
        "degraded": False,
    }

    response = UsageResponse.model_validate(payload)

    assert response.providers[0].budget_cny is None
    assert response.daily["research"].cap == 30
    assert response.cache.entries == response.cache.fresh + response.cache.stale
    assert UsageResponse.model_validate(response.model_dump()) == response
