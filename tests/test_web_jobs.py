from __future__ import annotations

import time
from datetime import date

from stay_agent.product.models import TripBrief
from stay_agent.product.pipeline import ResearchOutcome, StepResult
from stay_agent.web.contracts import TERMINAL_STATUSES
from stay_agent.web.jobs import JobRunner
from stay_agent.web.store import JobStore


class FakeCard:
    share_id = "s_test"

    def model_dump(self, mode="json"):
        return {"card_id": "card_test", "share_id": self.share_id, "hotels": []}


class FakeService:
    def __init__(self, settings):
        self.settings = settings

    def research(self, brief, *, on_event=None):
        on_event({"type": "research_started", "city": brief.city, "brief": {}})
        on_event({"type": "step_started", "step": "hotels"})
        on_event({"type": "step_finished", "step": "hotels", "status": "ok"})
        on_event({"type": "card_ready", "card_id": "card_test", "share_id": "s_test"})
        return ResearchOutcome(
            status="ready",
            card=FakeCard(),
            steps=[StepResult(step="hotels", status="ok", latency_ms=1)],
        )


class BoomService:
    def __init__(self, settings):
        pass

    def research(self, brief, *, on_event=None):
        raise ValueError("missing key")


def _brief() -> TripBrief:
    return TripBrief.model_validate(
        {
            "city": "上海",
            "checkin": "2027-01-10",
            "checkout": "2027-01-12",
            "budget_per_night": 800,
        },
        context={"today": date(2027, 1, 1)},
    )


TERMINAL_EVENTS = {"card_ready", "research_failed"}


def _wait(store: JobStore, job_id: str, timeout: float = 5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        record = store.get(job_id)
        if (
            record.status in TERMINAL_STATUSES
            and record.events
            and record.events[-1].get("type") in TERMINAL_EVENTS
        ):
            return record
        time.sleep(0.02)
    raise AssertionError("job did not reach a terminal event")


def test_runner_completes_and_emits_one_terminal(tmp_path):
    store = JobStore(tmp_path / "web.db")
    runner = JobRunner(store, settings=None, service_factory=FakeService)
    job_id = runner.submit(_brief(), source="replay", snapshot="x")

    record = _wait(store, job_id)
    runner.shutdown()

    assert record.status == "ready"
    assert record.card["card_id"] == "card_test"
    assert record.share_id == "s_test"
    types = [event["type"] for event in record.events]
    assert types[0] == "research_started"
    assert types[-1] == "card_ready"
    assert types.count("card_ready") == 1


def test_runner_maps_exception_to_failed(tmp_path):
    store = JobStore(tmp_path / "web.db")
    runner = JobRunner(store, settings=None, service_factory=BoomService)
    job_id = runner.submit(_brief(), source="replay", snapshot="x")

    record = _wait(store, job_id)
    runner.shutdown()

    assert record.status == "failed"
    assert "missing key" in record.error
    assert record.events[-1]["type"] == "research_failed"


class RetryFailService:
    def __init__(self, settings):
        pass

    def research(self, brief, *, on_event=None):
        return ResearchOutcome(
            status="failed",
            card=None,
            steps=[
                StepResult(
                    step="hotels",
                    status="failed",
                    retryable=True,
                    next_action="retry",
                )
            ],
            error="timeout",
            next_action="retry",
        )


def test_runner_preserves_retryable_terminal(tmp_path):
    store = JobStore(tmp_path / "web.db")
    runner = JobRunner(store, settings=None, service_factory=RetryFailService)
    job_id = runner.submit(_brief(), source="replay", snapshot="x")

    record = _wait(store, job_id)
    runner.shutdown()

    assert record.status == "failed"
    assert record.events[-1]["type"] == "research_failed"
    assert record.events[-1]["retryable"] is True
    assert record.events[-1]["step"] == "hotels"
