from __future__ import annotations

import inspect

import pytest

from stay_agent.product.adapters.base import ADAPTER_REGISTRY, CachedAdapter
from stay_agent.product.cache import CacheKey, ProviderCache
from stay_agent.product.quota import QuotaDecision, QuotaLedger

EXPECTED = {
    "serpapi-google-hotels",
    "open-meteo-weather",
    "amap-traffic",
    "serpapi-google-events",
    "bocha",
    "article",
}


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


def test_registry_is_complete():
    import stay_agent.product.service  # noqa: F401 - imports every adapter

    assert set(ADAPTER_REGISTRY) == EXPECTED


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_adapter_routes_through_cached_entry(name):
    import stay_agent.product.service  # noqa: F401

    assert "_cached(" in inspect.getsource(ADAPTER_REGISTRY[name])


def test_probe_adapter_hits_cache_before_network(tmp_path):
    calls: list[dict] = []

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
    try:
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
