from __future__ import annotations

from stay_agent.web.store import JobStore


def _brief():
    return {
        "city": "上海",
        "checkin": "2026-12-05",
        "checkout": "2026-12-07",
        "budget_per_night": 800,
    }


def test_create_get_and_events(tmp_path):
    store = JobStore(tmp_path / "web.db")
    job_id = store.create(_brief(), source="replay", snapshot="product-2026-11-28")

    record = store.get(job_id)
    assert record.status == "queued"
    assert record.brief["city"] == "上海"
    assert record.events == []

    assert store.append_event(job_id, {"type": "step_started", "step": "hotels"}) == 0
    assert store.append_event(job_id, {"type": "step_finished", "step": "hotels"}) == 1
    record = store.get(job_id)
    assert [event["type"] for event in record.events] == [
        "step_started",
        "step_finished",
    ]
    assert record.events[0]["id"] == 0


def test_finish_and_share_lookup(tmp_path):
    store = JobStore(tmp_path / "web.db")
    job_id = store.create(_brief(), source="replay", snapshot="x")
    store.finish(
        job_id,
        status="partial",
        steps=[{"step": "hotels", "status": "ok"}],
        card={"card_id": "card_1", "share_id": "s_1", "hotels": []},
        share_id="s_1",
        error=None,
        next_action=None,
    )

    record = store.get(job_id)
    assert record.status == "partial"
    assert record.card["share_id"] == "s_1"
    assert store.find_by_share("s_1").id == job_id
    assert store.find_by_share("missing") is None


def test_restart_marks_running_jobs_failed(tmp_path):
    path = tmp_path / "web.db"
    store = JobStore(path)
    job_id = store.create(_brief(), source="replay", snapshot="x")
    store.set_status(job_id, "researching")

    reopened = JobStore(path)
    record = reopened.get(job_id)

    assert record.status == "failed"
    assert "重启" in record.error
    assert record.next_action
    assert record.events[-1]["type"] == "research_failed"


def test_seed_example_is_idempotent(tmp_path):
    store = JobStore(tmp_path / "web.db")
    result = {
        "status": "partial",
        "source": "replay",
        "snapshot": "product-2026-11-28",
        "card": {"card_id": "card_1", "share_id": "s_1", "hotels": []},
        "steps": [],
    }

    assert store.seed_example(result) == "s_1"
    assert store.seed_example(result) == "s_1"

    record = store.get("example")
    assert record is not None
    assert record.status == "partial"
    assert record.events == []
