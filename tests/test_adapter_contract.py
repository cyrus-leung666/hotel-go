from __future__ import annotations

import inspect
import socket
import sqlite3

import httpx
import pytest

from stay_agent.product.adapters.base import ADAPTER_REGISTRY, CachedAdapter
from stay_agent.product.cache import (
    CacheBackendError,
    CacheKey,
    CacheUnavailable,
    CacheWaitTimeout,
    ProviderCache,
)
from stay_agent.product.context import CityEvents, CityTraffic, CityWeather
from stay_agent.product.hotels import SerpApiGoogleHotels
from stay_agent.product.pagefetch import ArticleFetcher
from stay_agent.product.quota import QuotaDecision, QuotaExhausted, QuotaLedger
from stay_agent.product.websearch import BochaSearch

EXPECTED = {
    "serpapi-google-hotels",
    "open-meteo-weather",
    "amap-traffic",
    "serpapi-google-events",
    "bocha",
    "article",
}

EXPECTED_NEXT_ACTION = "本月额度已用完，可稍后重试或切换演示模式"


def _provider_used(ledger: QuotaLedger, provider: str) -> int:
    return next(
        item["used"]
        for item in ledger.stats()["providers"]
        if item["provider"] == provider
    )


class _CountingCache:
    """ProviderCache proxy that counts ``resolve`` calls."""

    def __init__(self, inner: ProviderCache) -> None:
        self.inner = inner
        self.resolves = 0

    def resolve(self, *args, **kwargs):
        self.resolves += 1
        return self.inner.resolve(*args, **kwargs)


def _public_resolver(host, port):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]


def _json_transport(payload: dict):
    def factory(calls: list[str]) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(200, json=payload)

        return httpx.MockTransport(handler)

    return factory


def _article_transport():
    html = (
        "<html><head><title>攻略</title></head><body><article>"
        + "上海旅游" * 50
        + "</article></body></html>"
    )

    def factory(calls: list[str]) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            return httpx.Response(
                200,
                headers={"content-type": "text/html; charset=utf-8"},
                text=html,
            )

        return httpx.MockTransport(handler)

    return factory


class _SearchProbe:
    """Mixin providing the ``search`` operation used by the mode tests.

    Concrete probes subclass this together with ``CachedAdapter`` and
    implement ``fetch(value)``.
    """

    def search(self, value: str) -> tuple[str, str]:
        return self._cached(
            "search",
            {"value": value},
            lambda: self.fetch(value),
            lambda payload, freshness: (payload["value"], freshness.value),
        )

    def fetch(self, value: str) -> dict:
        raise NotImplementedError


class _ReplayStore:
    """Minimal snapshot store in replay mode."""

    record = False

    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.gets = 0

    def get(self, key: str) -> dict:
        self.gets += 1
        return dict(self.payload)


class _RecordingStore:
    """Minimal snapshot store in record mode."""

    record = True

    def __init__(self) -> None:
        self.puts: list[tuple[str, dict]] = []

    def get(self, key: str) -> dict:
        raise AssertionError("record mode must not read snapshots")

    def put(self, key: str, payload: dict) -> None:
        self.puts.append((key, payload))


class _SpyCache:
    """ProviderCache stand-in that counts calls and fails if used."""

    def __init__(self) -> None:
        self.resolves = 0

    def resolve(self, *args, **kwargs):
        self.resolves += 1
        raise AssertionError("cache.resolve must not be called")


def test_required_attributes_are_enforced():
    with pytest.raises(TypeError):
        class Broken(CachedAdapter):
            provider_name = "broken"
            # missing snapshot_source / operations / cache_ttl_s

    with pytest.raises(TypeError):
        class WrongOps(CachedAdapter):
            provider_name = "wrong-ops"
            snapshot_source = "wrong"
            operations = []  # not a tuple
            cache_ttl_s = 60


def test_provider_name_and_snapshot_source_must_be_non_empty_str():
    with pytest.raises(TypeError):
        class NullProviderName(CachedAdapter):
            provider_name = None
            snapshot_source = "probe-src"
            operations = ("op",)
            cache_ttl_s = 60

    with pytest.raises(TypeError):
        class EmptyProviderName(CachedAdapter):
            provider_name = ""
            snapshot_source = "probe-src"
            operations = ("op",)
            cache_ttl_s = 60

    with pytest.raises(TypeError):
        class EmptySnapshotSource(CachedAdapter):
            provider_name = "probe-empty-source"
            snapshot_source = ""
            operations = ("op",)
            cache_ttl_s = 60


def test_operations_must_be_non_empty_str_tuple():
    with pytest.raises(TypeError):
        class NonStrOperation(CachedAdapter):
            provider_name = "probe-non-str-op"
            snapshot_source = "probe-src"
            operations = ("op", 1)
            cache_ttl_s = 60


def test_cache_ttl_must_be_non_negative_int():
    with pytest.raises(TypeError):
        class NegativeTtl(CachedAdapter):
            provider_name = "probe-negative-ttl"
            snapshot_source = "probe-src"
            operations = ("op",)
            cache_ttl_s = -1

    with pytest.raises(TypeError):
        class NonIntTtl(CachedAdapter):
            provider_name = "probe-non-int-ttl"
            snapshot_source = "probe-src"
            operations = ("op",)
            cache_ttl_s = 60.0


def test_duplicate_provider_name_is_rejected():
    try:
        class First(CachedAdapter):
            provider_name = "probe-duplicate"
            snapshot_source = "probe-src"
            operations = ("op",)
            cache_ttl_s = 60

        assert ADAPTER_REGISTRY["probe-duplicate"] is First

        with pytest.raises(TypeError):
            class Duplicate(CachedAdapter):
                provider_name = "probe-duplicate"
                snapshot_source = "probe-src"
                operations = ("op",)
                cache_ttl_s = 60
    finally:
        ADAPTER_REGISTRY.pop("probe-duplicate", None)


def test_cache_mode_is_validated():
    try:
        class ModeProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-bad-mode"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60

            def fetch(self, value: str) -> dict:
                return {"value": value}

        with pytest.raises(ValueError):
            ModeProbe(cache_mode="cached")

        assert ModeProbe().cache_mode == "live"
        assert ModeProbe(cache_mode="bypass").cache_mode == "bypass"
    finally:
        ADAPTER_REGISTRY.pop("probe-bad-mode", None)


def test_registry_is_complete():
    import stay_agent.product.service  # noqa: F401 - imports every adapter

    assert set(ADAPTER_REGISTRY) == EXPECTED


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_adapter_routes_through_cached_entry(name):
    import stay_agent.product.service  # noqa: F401

    assert "_cached(" in inspect.getsource(ADAPTER_REGISTRY[name])


def test_probe_adapter_hits_cache_before_network(tmp_path):
    calls: list[dict] = []

    try:
        class Probe(CachedAdapter):
            provider_name = "probe-test"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def search(self, value: str) -> tuple[str, str]:
                def fetch() -> dict:
                    calls.append({"value": value})
                    return {"value": value, "n": len(calls)}

                return self._cached(
                    "search",
                    {"value": value},
                    fetch,
                    lambda payload, freshness: (payload["value"], freshness.value),
                )

        cache = ProviderCache(tmp_path / "cache.db")
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = Probe(cache=cache, quota=ledger)
        assert adapter.search("上海") == ("上海", "live")
        assert adapter.search("上海") == ("上海", "cached")
        assert len(calls) == 1
        used = {
            item["provider"]: item["used"]
            for item in ledger.stats()["providers"]
        }
        assert used["serpapi"] == 1  # the cache hit consumed no quota
    finally:
        ADAPTER_REGISTRY.pop("probe-test", None)

    import stay_agent.product.service  # noqa: F401
    assert set(ADAPTER_REGISTRY) == EXPECTED


def test_replay_mode_reads_snapshot_without_quota_or_cache(tmp_path):
    try:
        class ReplayProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-replay"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def fetch(self, value: str) -> dict:
                raise AssertionError("replay mode must not fetch live")

        store = _ReplayStore({"value": "snapshot"})
        cache = _SpyCache()
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = ReplayProbe(store=store, cache=cache, quota=ledger)

        assert adapter.search("上海") == ("snapshot", "live")
        assert store.gets == 1
        assert cache.resolves == 0
        assert _provider_used(ledger, "serpapi") == 0
    finally:
        ADAPTER_REGISTRY.pop("probe-replay", None)


def test_record_mode_fetches_and_persists_with_quota(tmp_path):
    calls: list[str] = []

    try:
        class RecordProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-record"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def fetch(self, value: str) -> dict:
                calls.append(value)
                return {"value": value, "n": len(calls)}

        store = _RecordingStore()
        cache = _SpyCache()
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = RecordProbe(store=store, cache=cache, quota=ledger)

        assert adapter.search("上海") == ("上海", "live")
        assert adapter.search("上海") == ("上海", "live")
        assert calls == ["上海", "上海"]
        assert len(store.puts) == 2
        assert cache.resolves == 0
        assert _provider_used(ledger, "serpapi") == 2
    finally:
        ADAPTER_REGISTRY.pop("probe-record", None)


def test_bypass_mode_raises_before_fetch_when_quota_exhausted(tmp_path):
    fetches: list[str] = []

    try:
        class BypassProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-bypass"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def fetch(self, value: str) -> dict:
                fetches.append(value)
                return {"value": value}

        cache = _SpyCache()
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 1})
        assert ledger.reserve("serpapi") == QuotaDecision.ALLOW
        adapter = BypassProbe(cache=cache, quota=ledger, cache_mode="bypass")

        with pytest.raises(QuotaExhausted) as excinfo:
            adapter.search("上海")

        assert excinfo.value.retryable is False
        assert excinfo.value.next_action == EXPECTED_NEXT_ACTION
        assert fetches == []
        assert cache.resolves == 0
    finally:
        ADAPTER_REGISTRY.pop("probe-bypass", None)


def test_cache_unavailable_maps_to_quota_exhausted():
    error = CacheUnavailable(
        CacheKey.build("probe-cache-unavailable", "search", {"value": "上海"}),
        QuotaDecision.DEGRADE,
    )

    class UnavailableCache:
        def resolve(self, *args, **kwargs):
            raise error

    try:
        class UnavailableProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-cache-unavailable"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60

            def fetch(self, value: str) -> dict:
                raise AssertionError("CacheUnavailable must not fetch live")

        adapter = UnavailableProbe(cache=UnavailableCache())

        with pytest.raises(QuotaExhausted) as excinfo:
            adapter.search("上海")

        exc = excinfo.value
        assert exc.retryable is False
        assert exc.next_action == EXPECTED_NEXT_ACTION
        assert isinstance(exc.__cause__, CacheUnavailable)
    finally:
        ADAPTER_REGISTRY.pop("probe-cache-unavailable", None)


def test_cache_wait_timeout_propagates_unchanged():
    timeout = CacheWaitTimeout("cache refresh timed out")

    class TimingOutCache:
        def resolve(self, *args, **kwargs):
            raise timeout

    try:
        class TimeoutProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-cache-timeout"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60

            def fetch(self, value: str) -> dict:
                raise AssertionError("a cache timeout must not fetch live")

        adapter = TimeoutProbe(cache=TimingOutCache())

        with pytest.raises(CacheWaitTimeout) as excinfo:
            adapter.search("上海")

        assert excinfo.value is timeout
    finally:
        ADAPTER_REGISTRY.pop("probe-cache-timeout", None)


def test_cache_backend_error_degrades_and_recaches(tmp_path):
    calls: list[str] = []

    class DegradedCache:
        def __init__(self) -> None:
            self.gets = 0
            self.puts: list[tuple[CacheKey, dict, int, int]] = []

        def resolve(self, *args, **kwargs):
            raise CacheBackendError("lease backend unavailable")

        def get(self, key):
            self.gets += 1
            return None

        def put(self, key, payload, *, ttl_s, stale_ttl_s):
            self.puts.append((key, payload, ttl_s, stale_ttl_s))

    try:
        class DegradedProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-cache-backend-error"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def fetch(self, value: str) -> dict:
                calls.append(value)
                return {"value": value, "n": len(calls)}

        cache = DegradedCache()
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = DegradedProbe(cache=cache, quota=ledger)

        assert adapter.search("上海") == ("上海", "live")
        assert calls == ["上海"]
        assert cache.gets == 1
        assert len(cache.puts) == 1
        key, payload, ttl_s, stale_ttl_s = cache.puts[0]
        assert isinstance(key, CacheKey)
        assert payload == {"value": "上海", "n": 1}
        assert ttl_s == 60
        assert stale_ttl_s == DegradedProbe.stale_ttl_s
        assert _provider_used(ledger, "serpapi") == 1
    finally:
        ADAPTER_REGISTRY.pop("probe-cache-backend-error", None)


def test_raw_sqlite_error_from_cache_resolve_propagates(tmp_path):
    calls: list[str] = []

    class RawSqliteErrorCache:
        def resolve(self, *args, **kwargs):
            raise sqlite3.OperationalError("disk I/O error")

    try:
        class RawSqliteErrorProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-raw-sqlite-error"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def fetch(self, value: str) -> dict:
                calls.append(value)
                return {"value": value}

        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = RawSqliteErrorProbe(
            cache=RawSqliteErrorCache(), quota=ledger
        )

        with pytest.raises(sqlite3.OperationalError):
            adapter.search("上海")
        assert calls == []
        assert _provider_used(ledger, "serpapi") == 0
    finally:
        ADAPTER_REGISTRY.pop("probe-raw-sqlite-error", None)


def test_lease_table_failure_serves_stale_without_fetch_or_quota(tmp_path):
    calls: list[str] = []

    try:
        class StaleLeaseProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-lease-failure-stale"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def fetch(self, value: str) -> dict:
                calls.append(value)
                return {"value": value}

        cache = ProviderCache(tmp_path / "cache.db")
        key = CacheKey.build(
            StaleLeaseProbe.provider_name, "search", {"value": "上海"}
        )
        cache.put(key, {"value": "上海"}, ttl_s=0, stale_ttl_s=3600)
        with cache._connect() as conn:
            conn.execute("DROP TABLE cache_leases")
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = StaleLeaseProbe(cache=cache, quota=ledger)

        assert adapter.search("上海") == ("上海", "stale")
        assert calls == []
        assert _provider_used(ledger, "serpapi") == 0
    finally:
        ADAPTER_REGISTRY.pop("probe-lease-failure-stale", None)


def test_lease_table_failure_cold_path_fetches_and_recaches(tmp_path):
    calls: list[str] = []

    try:
        class ColdLeaseProbe(_SearchProbe, CachedAdapter):
            provider_name = "probe-lease-failure-cold"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def fetch(self, value: str) -> dict:
                calls.append(value)
                return {"value": value, "n": len(calls)}

        cache = ProviderCache(tmp_path / "cache.db")
        with cache._connect() as conn:
            conn.execute("DROP TABLE cache_leases")
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = ColdLeaseProbe(cache=cache, quota=ledger)

        assert adapter.search("上海") == ("上海", "live")
        assert calls == ["上海"]
        assert _provider_used(ledger, "serpapi") == 1
        assert cache.stats()["entries"] == 1

        assert adapter.search("上海") == ("上海", "cached")
        assert calls == ["上海"]
        assert _provider_used(ledger, "serpapi") == 1
    finally:
        ADAPTER_REGISTRY.pop("probe-lease-failure-cold", None)


def test_unexpected_parse_error_does_not_evict(tmp_path):
    calls: list[str] = []

    try:
        class ParserBugProbe(CachedAdapter):
            provider_name = "probe-parser-bug"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def search(self, value: str) -> tuple[str, str]:
                def fetch() -> dict:
                    calls.append(value)
                    return {"value": value}

                def parse(payload: dict, freshness) -> tuple[str, str]:
                    raise RuntimeError("parser bug")

                return self._cached(
                    "search", {"value": value}, fetch, parse
                )

        cache = ProviderCache(tmp_path / "cache.db")
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = ParserBugProbe(cache=cache, quota=ledger)

        with pytest.raises(RuntimeError):
            adapter.search("上海")
        assert cache.stats()["entries"] == 1

        with pytest.raises(RuntimeError):
            adapter.search("上海")
        assert calls == ["上海"]
        assert cache.stats()["entries"] == 1
    finally:
        ADAPTER_REGISTRY.pop("probe-parser-bug", None)


def test_unparseable_payload_is_evicted_and_refetched(tmp_path):
    calls: list[str] = []

    try:
        class UnparseableProbe(CachedAdapter):
            provider_name = "probe-unparseable-payload"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60
            quota_provider = "serpapi"

            def search(self, value: str) -> tuple[str, str]:
                def fetch() -> dict:
                    calls.append(value)
                    return {"value": value, "properties": "not-a-list"}

                def parse(payload: dict, freshness) -> tuple[str, str]:
                    if not isinstance(payload.get("properties"), list):
                        raise ValueError("properties must be a list")
                    return payload["value"], freshness.value

                return self._cached(
                    "search", {"value": value}, fetch, parse
                )

        cache = ProviderCache(tmp_path / "cache.db")
        ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
        adapter = UnparseableProbe(cache=cache, quota=ledger)

        with pytest.raises(ValueError):
            adapter.search("上海")
        assert cache.stats()["entries"] == 0

        with pytest.raises(ValueError):
            adapter.search("上海")
        assert calls == ["上海", "上海"]
    finally:
        ADAPTER_REGISTRY.pop("probe-unparseable-payload", None)


def test_degraded_backend_evicts_rejected_payloads(tmp_path):
    calls: list[str] = []

    try:
        class RejectingProbe(CachedAdapter):
            provider_name = "probe-degraded-unparseable"
            snapshot_source = "probe-src"
            operations = ("search",)
            cache_ttl_s = 60

            def search(self, value: str) -> tuple[str, str]:
                def fetch() -> dict:
                    calls.append(value)
                    return {"value": value}

                def parse(payload: dict, freshness) -> tuple[str, str]:
                    raise ValueError("payload rejected")

                return self._cached("search", {"value": value}, fetch, parse)

        cache = ProviderCache(tmp_path / "cache.db")
        key = CacheKey.build(
            RejectingProbe.provider_name, "search", {"value": "上海"}
        )
        cache.put(key, {"value": "上海"}, ttl_s=0, stale_ttl_s=3600)
        with cache._connect() as conn:
            conn.execute("DROP TABLE cache_leases")
        adapter = RejectingProbe(cache=cache)

        # The degraded path serves the stale entry without a live fetch; the
        # rejected payload must be evicted before the parse error propagates.
        with pytest.raises(ValueError):
            adapter.search("上海")
        assert calls == []
        assert cache.stats()["entries"] == 0

        # Still degraded and now cold: fetch live, cache, reject, evict again.
        with pytest.raises(ValueError):
            adapter.search("上海")
        assert calls == ["上海"]
        assert cache.stats()["entries"] == 0
    finally:
        ADAPTER_REGISTRY.pop("probe-degraded-unparseable", None)


def test_every_registered_adapter_serves_second_call_from_cache(tmp_path):
    import stay_agent.product.service  # noqa: F401 - imports every adapter

    ledger = QuotaLedger(
        tmp_path / "ops.db", budgets={"serpapi": 10, "bocha": 10}
    )
    inner_cache = ProviderCache(tmp_path / "cache.db")

    def hotels_runner(transport, cache):
        adapter = SerpApiGoogleHotels(
            "key", transport=transport, cache=cache, quota=ledger
        )
        return adapter, lambda: adapter.search(
            "上海", "2026-12-05", "2026-12-07"
        )

    def weather_runner(transport, cache):
        adapter = CityWeather(
            transport=transport, cache=cache, quota=ledger
        )
        return adapter, lambda: adapter.fetch(
            "上海", "2026-12-05", "2026-12-07"
        )

    def traffic_runner(transport, cache):
        adapter = CityTraffic(
            "key", transport=transport, cache=cache, quota=ledger
        )
        return adapter, lambda: adapter.route("上海")

    def events_runner(transport, cache):
        adapter = CityEvents(
            "key", transport=transport, cache=cache, quota=ledger
        )
        return adapter, lambda: adapter.search(
            "上海", "2026-12-05", "2026-12-07"
        )

    def bocha_runner(transport, cache):
        adapter = BochaSearch(
            "key", transport=transport, cache=cache, quota=ledger
        )
        return adapter, lambda: adapter.search("上海 酒店")

    def article_runner(transport, cache):
        adapter = ArticleFetcher(
            transport=transport, resolver=_public_resolver, cache=cache
        )
        return adapter, lambda: adapter.fetch("https://example.com/a")

    entries = [
        (
            "serpapi-google-hotels",
            _json_transport(
                {
                    "properties": [
                        {
                            "name": "测试酒店",
                            "rate_per_night": {"extracted_lowest": 688},
                            "property_token": "tok-1",
                            "overall_rating": 4.6,
                            "reviews": 100,
                        }
                    ]
                }
            ),
            hotels_runner,
        ),
        (
            "open-meteo-weather",
            _json_transport(
                {
                    "daily": {
                        "time": ["2026-12-05"],
                        "weather_code": [1],
                        "temperature_2m_max": [20],
                        "temperature_2m_min": [12],
                        "precipitation_sum": [0],
                    }
                }
            ),
            weather_runner,
        ),
        (
            "amap-traffic",
            _json_transport(
                {
                    "status": "1",
                    "route": {
                        "paths": [
                            {
                                "distance": "1000",
                                "duration": "600",
                                "traffic_lights": "1",
                            }
                        ]
                    },
                }
            ),
            traffic_runner,
        ),
        (
            "serpapi-google-events",
            _json_transport({"events_results": []}),
            events_runner,
        ),
        (
            "bocha",
            _json_transport(
                {"code": 200, "data": {"webPages": {"value": []}}}
            ),
            bocha_runner,
        ),
        ("article", _article_transport(), article_runner),
    ]

    cases = {}
    for name, transport_factory, runner in entries:
        requests: list[str] = []
        cache = _CountingCache(inner_cache)
        adapter, invoke = runner(transport_factory(requests), cache)
        assert type(adapter) is ADAPTER_REGISTRY[name]
        invoke()
        invoke()
        assert len(requests) == 1, name
        assert cache.resolves == 2, name
        cases[name] = adapter

    assert set(cases) == set(ADAPTER_REGISTRY) == EXPECTED

    used = {
        item["provider"]: item["used"]
        for item in ledger.stats()["providers"]
    }
    assert used == {"serpapi": 2, "bocha": 1}


def test_adapter_rejects_stale_window_shorter_than_ttl():
    with pytest.raises(TypeError, match="stale_ttl_s"):

        class BadStaleWindow(CachedAdapter):
            provider_name = "bad-stale-window"
            snapshot_source = "bad-stale-window"
            operations = ("search",)
            cache_ttl_s = 60
            stale_ttl_s = 30
