from __future__ import annotations

from datetime import date

import stay_agent.product.service as service_module
from stay_agent.config import Settings
from stay_agent.product.models import TripBrief
from stay_agent.product.pipeline import ResearchOutcome
from stay_agent.product.service import ResearchService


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


def _service(*, source: str, traffic: object, websearch: object) -> ResearchService:
    service = ResearchService.__new__(ResearchService)
    service.settings = Settings(
        _env_file=None,
        data_source=source,
        fake_llm=source != "live",
        serpapi_api_key="test",
        deepseek_api_key="test",
    )
    service.hotels = object()
    service.weather = None
    service.traffic = traffic
    service.events = None
    service.websearch = websearch
    service.pagefetch = None
    service.llm = None
    service.cache = None
    service.quota = None
    service.cache_mode = "live"
    return service


def test_live_missing_optional_providers_marks_partial(monkeypatch):
    outcome = ResearchOutcome(status="ready", card=None, steps=[])
    monkeypatch.setattr(
        service_module, "run_research", lambda *args, **kwargs: outcome
    )
    service = _service(source="live", traffic=None, websearch=None)

    result = service.research(_brief())

    assert result.status == "partial"
    assert {step.step for step in result.steps} == {"traffic", "web_1"}
    assert all(step.status == "skipped" for step in result.steps)


def test_replay_does_not_report_missing_live_providers(monkeypatch):
    outcome = ResearchOutcome(status="ready", card=None, steps=[])
    monkeypatch.setattr(
        service_module, "run_research", lambda *args, **kwargs: outcome
    )
    service = _service(source="replay", traffic=None, websearch=None)

    result = service.research(_brief())

    assert result.status == "ready"
    assert result.steps == []


def test_live_with_optional_providers_stays_ready(monkeypatch):
    outcome = ResearchOutcome(status="ready", card=None, steps=[])
    monkeypatch.setattr(
        service_module, "run_research", lambda *args, **kwargs: outcome
    )
    service = _service(source="live", traffic=object(), websearch=object())

    result = service.research(_brief())

    assert result.status == "ready"
    assert result.steps == []


def test_live_service_builds_cache_and_quota(tmp_path):
    settings = Settings(
        _env_file=None,
        data_source="live",
        fake_llm=True,
        serpapi_api_key="test",
        bocha_api_key="test",
        amap_api_key="test",
        cache_db_path=tmp_path / "ops.db",
        serpapi_quota_sync=False,
    )
    service = ResearchService(settings)
    assert service.cache is not None
    assert service.quota is not None
    assert service.hotels.cache is service.cache
    assert service.hotels.quota is service.quota
    assert service.websearch.quota is service.quota


def test_record_mode_bypasses_cache(tmp_path):
    settings = Settings(
        _env_file=None,
        data_source="live",
        fake_llm=True,
        serpapi_api_key="test",
        record_snapshot=True,
        snapshot_id="snap-test",
        snapshot_dir=tmp_path / "snapshots",
        cache_db_path=tmp_path / "ops.db",
        serpapi_quota_sync=False,
    )
    service = ResearchService(settings)
    assert service.cache is None
    assert service.hotels.cache_mode == "bypass"


def test_deepseek_budget_falls_back_to_template(tmp_path, monkeypatch):
    settings = Settings(
        _env_file=None,
        data_source="live",
        fake_llm=False,
        serpapi_api_key="test",
        deepseek_api_key="test",
        cache_db_path=tmp_path / "ops.db",
        deepseek_monthly_budget_cny=1.0,
        serpapi_quota_sync=False,
    )
    service = ResearchService(settings)
    outcome = ResearchOutcome(status="ready", card=None, steps=[])
    captured = {}

    def fake_run_research(*args, **kwargs):
        captured["llm"] = kwargs["llm"]
        return outcome

    monkeypatch.setattr(service_module, "run_research", fake_run_research)
    service.quota.record_cost("deepseek", 1.0)

    service.research(_brief())

    assert captured["llm"] is None
