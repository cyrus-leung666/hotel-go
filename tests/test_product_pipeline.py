import json
import threading
from datetime import date, timedelta

import pytest

import stay_agent.product.pipeline as pipeline_module
from stay_agent.llm import LLMResponse, ScriptedLLM
from stay_agent.product.models import HotelOffer, TripBrief, WebResult
from stay_agent.product.pagefetch import PageText
from stay_agent.product.pipeline import _call, run_research
from stay_agent.sources.base import SourceError

TODAY = date.today()


def _brief():
    return TripBrief.model_validate({
        "city": "上海",
        "checkin": (TODAY + timedelta(days=10)).isoformat(),
        "checkout": (TODAY + timedelta(days=12)).isoformat(),
        "budget_per_night": 800,
        "party": "带老人",
        "preferences": ["含早"],
    })


def _offer(hotel_id, price):
    return HotelOffer(
        hotel_id=hotel_id,
        name=hotel_id,
        rating=4.5,
        review_count=1000,
        price_cny=price,
        fetched_at="2026-11-26T00:00:00Z",
        source="fake",
        lat=31.23,
        lon=121.47,
    )


def _web(index, url=None):
    return WebResult(
        id=f"w-{index}",
        title=f"article {index}",
        url=url or f"https://example.com/{index}",
        fetched_at="2026-11-26",
    )


class FakeHotels:
    def __init__(self, offers):
        self.offers = offers

    def search(self, city, checkin, checkout, **kwargs):
        return self.offers


class ErrorHotels:
    def __init__(self, message):
        self.message = message

    def search(self, city, checkin, checkout, **kwargs):
        raise SourceError(self.message)


class FakeWeather:
    def fetch(self, city, checkin, checkout):
        return {"summary": "多云", "source": "fake", "fetched_at": "2026-11-26"}


class FailingWeather:
    def fetch(self, city, checkin, checkout):
        raise RuntimeError("weather down")


class FakeTraffic:
    def route(self, city, origin=None):
        return {"summary": "20 分钟", "source": "fake", "fetched_at": "2026-11-26"}


class FakeEvents:
    def search(self, city, start, end):
        return {"summary": "暂无活动数据", "source": "fake", "fetched_at": "2026-11-26"}


class FakeWebSearch:
    def __init__(self, results):
        self.results = results
        self.queries = []

    def search(self, query, *, count=5):
        self.queries.append(query)
        return self.results[:count]


class FakePageFetch:
    def __init__(self):
        self.urls = []

    def fetch(self, url):
        self.urls.append(url)
        return PageText(url=url, title="article", text="body", fetched_at="2026-11-26")


class SelectivePageFetch(FakePageFetch):
    def __init__(self, bad_urls):
        super().__init__()
        self.bad_urls = set(bad_urls)

    def fetch(self, url):
        self.urls.append(url)
        if url in self.bad_urls:
            raise SourceError("no article text extracted")
        return PageText(
            url=url, title="article", text="body", fetched_at="2026-11-26"
        )


class FailingLLM:
    def chat(self, messages, tools):
        raise RuntimeError("llm down")


def _valid_draft():
    return {
        "hotels": [
            {
                "hotel_id": hotel_id,
                "reasons": ["在预算内"],
                "tradeoffs": [],
                "evidence_ids": ["src_hotel"],
            }
            for hotel_id in ("h-a", "h-b")
        ],
        "why_not": [{"name": "某高分酒店", "reason": "位置在外滩，通勤太久"}],
        "recommendation": {"summary": "预算优先 A"},
    }


class TokenLLM:
    model = "scripted"

    def __init__(self, contents):
        self.contents = list(contents)
        self.calls = 0

    def chat(self, messages, tools):
        self.calls += 1
        content = self.contents.pop(0)
        return LLMResponse(
            content=content, prompt_tokens=1000, completion_tokens=100
        )


class SlowTokenLLM(TokenLLM):
    def __init__(self, contents):
        super().__init__(contents)
        self.gate = threading.Event()

    def chat(self, messages, tools):
        self.gate.wait(5.0)
        return super().chat(messages, tools)


class ExitLLM:
    model = "scripted"

    def chat(self, messages, tools):
        raise SystemExit(1)


def test_pipeline_ready_without_llm():
    events = []
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        weather=FakeWeather(),
        traffic=FakeTraffic(),
        events=FakeEvents(),
        llm=None,
        on_event=events.append,
    )
    assert outcome.status == "ready"
    assert outcome.card is not None
    assert len(outcome.card.hotels) == 2
    assert any(event["type"] == "step_finished" for event in events)
    assert any(event["type"] == "card_ready" for event in events)


def test_pipeline_partial_when_optional_step_fails():
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        weather=FailingWeather(),
        traffic=FakeTraffic(),
        events=FakeEvents(),
        llm=None,
    )
    assert outcome.status == "partial"
    assert outcome.card is not None
    assert any(step.status == "failed" for step in outcome.steps)


def test_pipeline_failed_without_hotels():
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([]),
        weather=FakeWeather(),
        llm=None,
    )
    assert outcome.status == "failed"
    assert outcome.card is None
    assert outcome.next_action


def test_pipeline_partial_when_llm_fails():
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        weather=FakeWeather(),
        llm=FailingLLM(),
    )
    assert outcome.status == "partial"
    assert outcome.card is not None
    assert outcome.card.model == "template:scripted"
    synth = [step for step in outcome.steps if step.step == "synthesize"]
    assert synth and synth[0].status == "failed"
    assert "llm" in synth[0].error


def test_failure_events_include_reason_and_retry_fields():
    events = []
    run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688)]),
        weather=FailingWeather(),
        llm=None,
        on_event=events.append,
    )
    failed = [
        event
        for event in events
        if event["type"] == "step_finished" and event["status"] == "failed"
    ]
    assert failed
    event = failed[0]
    assert event["step"] == "weather"
    assert event["reason"] == "weather down"
    assert event["retryable"] is True
    assert event["next_action"]
    card_ready = [event for event in events if event["type"] == "card_ready"]
    assert card_ready[0]["status"] == "partial"


def test_research_failed_event_has_step_and_next_action():
    events = []
    outcome = run_research(_brief(), hotels=FakeHotels([]), on_event=events.append)
    failed = [event for event in events if event["type"] == "research_failed"]
    assert failed
    assert failed[0]["step"] == "hotels"
    assert failed[0]["reason"] == "酒店价格不可用：未找到候选酒店"
    assert failed[0]["retryable"] is False
    assert failed[0]["next_action"] == outcome.next_action


def test_call_timeout_marks_step_failed():
    gate = threading.Event()
    try:
        result, value = _call("slow", gate.wait, 0.05, None)
    finally:
        gate.set()
    assert result.status == "failed"
    assert result.error == "timeout after 0.05s"
    assert result.retryable is True
    assert value is None


def test_pipeline_does_not_fetch_pages_without_llm():
    pagefetch = FakePageFetch()
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688)]),
        websearch=FakeWebSearch([_web(1)]),
        pagefetch=pagefetch,
        llm=None,
    )
    assert outcome.status == "ready"
    assert pagefetch.urls == []


def test_pipeline_dedupes_and_limits_web_results():
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688)]),
        websearch=FakeWebSearch([_web(1), _web(2), _web(1)]),
        llm=None,
        web_results_limit=6,
    )
    assert outcome.card is not None
    web_sources = [
        source for source in outcome.card.sources if source["kind"] == "web"
    ]
    assert [source["url"] for source in web_sources] == [
        "https://example.com/1",
        "https://example.com/2",
    ]


def test_job_deadline_skips_optional_steps():
    now = [0.0]

    class AdvancingHotels(FakeHotels):
        def search(self, city, checkin, checkout, **kwargs):
            now[0] = 10_000.0
            return self.offers

    outcome = run_research(
        _brief(),
        hotels=AdvancingHotels([_offer("h-a", 688)]),
        weather=FakeWeather(),
        traffic=FakeTraffic(),
        events=FakeEvents(),
        websearch=FakeWebSearch([_web(1)]),
        llm=None,
        job_timeout_s=120.0,
        clock=lambda: now[0],
    )
    assert outcome.status == "partial"
    assert outcome.card is not None
    skipped = {step.step for step in outcome.steps if step.status == "skipped"}
    assert {"weather", "traffic", "events", "web_1", "web_2"} <= skipped


def test_broken_event_callback_does_not_fail_research():
    def boom(event):
        raise RuntimeError("sse down")

    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688)]),
        llm=None,
        on_event=boom,
    )
    assert outcome.status == "ready"
    assert outcome.card is not None


def test_pipeline_falls_back_to_extra_page_candidates():
    pagefetch = SelectivePageFetch({_web(3).url})
    llm = ScriptedLLM([{"final": json.dumps(_valid_draft())}])
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        websearch=FakeWebSearch([_web(i) for i in range(1, 6)]),
        pagefetch=pagefetch,
        llm=llm,
        max_pages=3,
    )
    assert outcome.status == "ready"
    assert outcome.card is not None
    assert pagefetch.urls == [
        f"https://example.com/{index}" for index in (1, 2, 3, 4)
    ]
    statuses = {step.step: step.status for step in outcome.steps}
    assert statuses["page_3"] == "failed"
    assert statuses["page_4"] == "ok"
    assert "page_5" not in statuses


def test_pipeline_partial_when_page_quota_not_filled():
    pagefetch = SelectivePageFetch({_web(i).url for i in (3, 4, 5)})
    llm = ScriptedLLM([{"final": json.dumps(_valid_draft())}])
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        websearch=FakeWebSearch([_web(i) for i in range(1, 6)]),
        pagefetch=pagefetch,
        llm=llm,
        max_pages=3,
    )
    assert outcome.status == "partial"
    assert outcome.card is not None
    assert pagefetch.urls == [
        f"https://example.com/{index}" for index in (1, 2, 3, 4, 5)
    ]
    assert sum(
        1 for step in outcome.steps if step.step.startswith("page_") and step.status == "ok"
    ) == 2


def test_pipeline_fetches_first_max_pages_with_llm():
    pagefetch = FakePageFetch()
    llm = ScriptedLLM([{"final": json.dumps(_valid_draft())}])
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        websearch=FakeWebSearch([_web(1), _web(2), _web(3), _web(4), _web(5)]),
        pagefetch=pagefetch,
        llm=llm,
        max_pages=2,
    )
    assert outcome.status == "ready"
    assert outcome.card is not None
    assert outcome.card.model == "scripted"
    assert pagefetch.urls == [
        "https://example.com/1",
        "https://example.com/2",
    ]


@pytest.mark.parametrize(
    "message",
    [
        "SERPAPI_API_KEY is not configured",
        "serpapi google_hotels error: Invalid API key",
        "request failed (401): unauthorized",
    ],
)
def test_configuration_errors_are_not_retryable(message):
    outcome = run_research(_brief(), hotels=ErrorHotels(message), llm=None)
    assert outcome.status == "failed"
    assert message in outcome.error
    assert outcome.next_action == "检查服务配置或输入后重试"
    assert outcome.steps[0].retryable is False


def test_failed_synthesis_preserves_attempt_cost():
    llm = TokenLLM(["not json"] * 2)
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        llm=llm,
    )
    assert outcome.status == "partial"
    assert outcome.card is not None
    assert outcome.card.model == "template:scripted"
    assert outcome.card.cost_cny > 0
    assert llm.calls == 2


def test_synthesis_timeout_does_not_record_unknown_cost(monkeypatch):
    monkeypatch.setitem(pipeline_module.STEP_TIMEOUTS, "synthesize", 0.05)
    llm = SlowTokenLLM([json.dumps(_valid_draft())] * 2)
    try:
        outcome = run_research(
            _brief(),
            hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
            llm=llm,
        )
    finally:
        llm.gate.set()
    assert outcome.status == "partial"
    assert outcome.card is not None
    assert outcome.card.model == "template:scripted"
    assert outcome.card.cost_cny == 0.0
    synth = [step for step in outcome.steps if step.step == "synthesize"]
    assert synth and synth[0].status == "failed"
    assert synth[0].error == "timeout after 0.05s"


def test_base_exception_is_reported_as_failed_step():
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        llm=ExitLLM(),
    )
    assert outcome.status == "partial"
    assert outcome.card is not None
    synth = [step for step in outcome.steps if step.step == "synthesize"]
    assert synth and synth[0].status == "failed"
    assert synth[0].retryable is False


def test_optional_steps_reserve_budget_for_synthesis():
    now = [0.0]

    class AdvancingHotels(FakeHotels):
        def search(self, city, checkin, checkout, **kwargs):
            now[0] = 80.0
            return self.offers

    llm = ScriptedLLM([{"final": json.dumps(_valid_draft())}])
    outcome = run_research(
        _brief(),
        hotels=AdvancingHotels([_offer("h-a", 688), _offer("h-b", 900)]),
        weather=FakeWeather(),
        websearch=FakeWebSearch([_web(1)]),
        llm=llm,
        job_timeout_s=120.0,
        clock=lambda: now[0],
    )
    synth = [step for step in outcome.steps if step.step == "synthesize"]
    assert synth and synth[0].status == "ok"
    assert outcome.card is not None
    assert outcome.card.model == "scripted"
    assert outcome.status == "partial"


def test_call_emits_step_started_before_finished():
    events = []
    result, value = _call("demo", lambda: 7, 2, events.append)

    assert result.status == "ok"
    assert value == 7
    assert [event["type"] for event in events] == ["step_started", "step_finished"]


def test_run_research_emits_step_started():
    events = []
    outcome = run_research(
        _brief(),
        hotels=FakeHotels([_offer("a", 400)]),
        on_event=events.append,
    )

    assert outcome.status == "ready"
    assert any(event["type"] == "step_started" for event in events)


def test_quota_exhausted_is_not_retryable():
    from stay_agent.product.pipeline import _is_retryable
    from stay_agent.product.quota import QuotaExhausted

    assert _is_retryable(QuotaExhausted("serpapi", next_action="稍后重试")) is False


def test_quota_exhausted_step_keeps_specific_next_action():
    from stay_agent.product.pipeline import _call
    from stay_agent.product.quota import QuotaExhausted

    def boom():
        raise QuotaExhausted(
            "serpapi", next_action="本月额度已用完，可稍后重试或切换演示模式"
        )

    result, value = _call("hotels", boom, 5.0, None)

    assert value is None
    assert result.status == "failed"
    assert result.retryable is False
    assert result.next_action == "本月额度已用完，可稍后重试或切换演示模式"


def test_hotel_quota_failure_preserves_specific_next_action():
    from stay_agent.product.quota import QuotaExhausted

    message = "本月额度已用完，可稍后重试或切换演示模式"

    class QuotaHotels:
        def search(self, city, checkin, checkout, **kwargs):
            raise QuotaExhausted("serpapi", next_action=message)

    events = []
    outcome = run_research(
        _brief(), hotels=QuotaHotels(), llm=None, on_event=events.append
    )

    assert outcome.status == "failed"
    assert outcome.card is None
    assert outcome.next_action == message
    assert outcome.steps[0].next_action == message
    failed = [event for event in events if event["type"] == "research_failed"]
    assert failed
    assert failed[0]["next_action"] == message


def test_source_error_declared_retryable_wins_over_markers():
    from stay_agent.product.pipeline import _is_retryable

    class DeclaredRetryable(SourceError):
        retryable = True

    assert _is_retryable(DeclaredRetryable("invalid api key")) is True


def test_source_error_declared_non_retryable_wins_over_neutral_message():
    from stay_agent.product.pipeline import _is_retryable

    class DeclaredTerminal(SourceError):
        retryable = False

    assert _is_retryable(DeclaredTerminal("temporary network glitch")) is False
