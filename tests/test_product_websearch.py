import hashlib
import json

import httpx
import pytest

from stay_agent.product.cache import ProviderCache
from stay_agent.product.quota import QuotaLedger
from stay_agent.product.websearch import BochaSearch
from stay_agent.sources.base import ConfigurationError, SnapshotStore, SourceError

PAYLOAD = {
    "code": 200,
    "log_id": "log-1",
    "data": {
        "webPages": {
            "value": [
                {
                    "name": "上海酒店怎么选",
                    "url": "https://example.com/a",
                    "snippet": "避开外滩高价",
                    "summary": "长摘要",
                    "siteName": "example",
                    "datePublished": "2026-11-01",
                }
            ]
        }
    },
}

# Distinct value a re-stamping cache hit would emit; the first fetch runs
# before this is patched in, so a genuine cache hit must not contain it.
SENTINEL_FETCHED_AT = "2099-01-01T00:00:00+00:00"


def _provider_used(ledger: QuotaLedger, provider: str) -> int:
    return next(
        item["used"]
        for item in ledger.stats()["providers"]
        if item["provider"] == provider
    )


def test_bocha_parses_results():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert str(request.url) == "https://api.bocha.cn/v1/web-search"
        assert request.headers["authorization"] == "Bearer test-key"
        assert json.loads(request.content) == {
            "query": "上海 酒店 怎么选",
            "count": 3,
            "summary": True,
            "freshness": "noLimit",
        }
        return httpx.Response(200, json=PAYLOAD)

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    results = search.search("上海 酒店 怎么选", count=3)

    assert len(results) == 1
    result = results[0]
    expected_id = "web-" + hashlib.sha1(
        "上海酒店怎么选|https://example.com/a".encode("utf-8")
    ).hexdigest()[:12]
    assert result.id == expected_id
    assert result.title == "上海酒店怎么选"
    assert result.url == "https://example.com/a"
    assert result.snippet == "避开外滩高价"
    assert result.summary == "长摘要"
    assert result.site_name == "example"
    assert result.published_at == "2026-11-01"
    assert result.query == "上海 酒店 怎么选"
    assert result.fetched_at


def test_bocha_error_code_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": 403, "msg": "insufficient balance"})

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="403"):
        search.search("上海 酒店")


@pytest.mark.parametrize(
    "payload",
    [
        {"code": 200, "data": []},
        {"code": 200, "data": {"webPages": [1]}},
        {"code": 200, "data": {"webPages": {"value": {}}}},
    ],
    ids=["data-list", "webPages-list", "value-dict"],
)
def test_bocha_malformed_shape_raises(payload):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="unexpected bocha response"):
        search.search("上海 酒店")


def test_bocha_missing_data_returns_empty():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": 200})

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    assert search.search("上海 酒店") == []


def test_bocha_filters_url_less_items_before_count_cap():
    payload = {
        "code": 200,
        "data": {
            "webPages": {
                "value": [
                    {"name": "无链接"},
                    {"name": "一", "url": "https://example.com/1"},
                    {"name": "二", "url": "https://example.com/2"},
                    {"name": "三", "url": "https://example.com/3"},
                ]
            }
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    results = search.search("上海 酒店", count=2)

    assert [result.url for result in results] == [
        "https://example.com/1",
        "https://example.com/2",
    ]


def test_bocha_snapshot_round_trip(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=PAYLOAD)

    store = SnapshotStore(tmp_path, "demo", record=True)
    recorded = BochaSearch(
        "test-key", store=store, transport=httpx.MockTransport(handler)
    ).search("上海 酒店", count=2)
    replay_store = SnapshotStore(tmp_path, "demo")
    replayed = BochaSearch("", store=replay_store).search("上海 酒店", count=2)

    assert [
        result.model_dump(exclude={"fetched_at"}) for result in replayed
    ] == [
        result.model_dump(exclude={"fetched_at"}) for result in recorded
    ]


def test_bocha_missing_key_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("network call attempted")

    transport = httpx.MockTransport(handler)
    with pytest.raises(ConfigurationError, match="BOCHA_API_KEY"):
        BochaSearch("", transport=transport).search("上海 酒店")


def test_bocha_retries_rate_limit_once():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(429)
        return httpx.Response(200, json=PAYLOAD)

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    results = search.search("上海 酒店")

    assert len(results) == 1
    assert calls["count"] == 2


def test_bocha_cache_hit_skips_http(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"code": 200, "data": {"webPages": {"value": []}}})

    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"bocha": 10})
    search = BochaSearch(
        "key",
        transport=httpx.MockTransport(handler),
        cache=cache,
        quota=ledger,
    )
    search.search("上海 酒店")
    search.search("上海 酒店")
    assert len(calls) == 1
    assert _provider_used(ledger, "bocha") == 1


def test_bocha_cache_hit_preserves_fetched_at(tmp_path, monkeypatch):
    def handler(request):
        return httpx.Response(200, json=PAYLOAD)

    cache = ProviderCache(tmp_path / "cache.db")
    search = BochaSearch(
        "test-key", transport=httpx.MockTransport(handler), cache=cache
    )
    first = search.search("上海 酒店", count=2)
    assert first
    original_fetched_at = first[0].fetched_at
    monkeypatch.setattr(
        "stay_agent.product.websearch.utc_now", lambda: SENTINEL_FETCHED_AT
    )
    second = search.search("上海 酒店", count=2)
    assert second == first
    assert second[0].fetched_at == original_fetched_at
    assert second[0].fetched_at != SENTINEL_FETCHED_AT


def test_bocha_malformed_payload_is_not_cached(tmp_path):
    calls = {"count": 0}

    def handler(request):
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(200, json={"code": 200, "data": []})
        return httpx.Response(200, json=PAYLOAD)

    cache = ProviderCache(tmp_path / "cache.db")
    search = BochaSearch(
        "test-key", transport=httpx.MockTransport(handler), cache=cache
    )
    with pytest.raises(SourceError, match="unexpected bocha response"):
        search.search("上海 酒店")
    assert cache.stats()["entries"] == 0
    results = search.search("上海 酒店")
    assert len(results) == 1
    assert calls["count"] == 2


def test_bocha_cache_key_includes_query(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"code": 200, "data": {"webPages": {"value": []}}})

    cache = ProviderCache(tmp_path / "cache.db")
    search = BochaSearch(
        "key",
        transport=httpx.MockTransport(handler),
        cache=cache,
    )
    search.search("上海 酒店")
    search.search("上海 景点")
    assert len(calls) == 2
