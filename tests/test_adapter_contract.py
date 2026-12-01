from __future__ import annotations

import inspect

import pytest

from stay_agent.product.adapters.base import ADAPTER_REGISTRY, CachedAdapter
from stay_agent.product.cache import (
    CacheKey,
    CacheUnavailable,
    CacheWaitTimeout,
    ProviderCache,
)
from stay_agent.product.quota import QuotaDecision, QuotaExhausted, QuotaLedger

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
