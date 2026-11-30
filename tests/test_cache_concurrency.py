from __future__ import annotations

import threading
import time

import pytest

from stay_agent.product.cache import CacheKey, CacheUnavailable, CacheWaitTimeout, ProviderCache
from stay_agent.product.quota import QuotaDecision


def _key():
    return CacheKey.build("serpapi-google-hotels", "search", {"city": "上海"})


def test_single_flight_within_process(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    calls: list[int] = []

    def fetch() -> dict:
        calls.append(1)
        time.sleep(0.3)
        return {"properties": [1]}

    results: list[dict] = []
    barrier = threading.Barrier(8)

    def worker() -> None:
        barrier.wait()
        payload, freshness = cache.resolve(
            key,
            ttl_s=60,
            stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW,
            fetch_live=fetch,
        )
        results.append(payload)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(calls) == 1
    assert results == [{"properties": [1]}] * 8


def test_second_instance_reads_fresh_entry(tmp_path):
    db = tmp_path / "cache.db"
    first = ProviderCache(db)
    second = ProviderCache(db, lease_wait_s=0.3)
    key = _key()
    calls: list[int] = []

    def slow_fetch() -> dict:
        calls.append(1)
        time.sleep(0.5)
        return {"properties": [1]}

    payload, _ = first.resolve(
        key, ttl_s=60, stale_ttl_s=3600,
        reserve=lambda: QuotaDecision.ALLOW, fetch_live=slow_fetch,
    )
    assert payload == {"properties": [1]}

    # A second instance sees the fresh entry after the first release.
    payload2, freshness2 = second.resolve(
        key, ttl_s=60, stale_ttl_s=3600,
        reserve=lambda: QuotaDecision.ALLOW, fetch_live=slow_fetch,
    )
    assert payload2 == {"properties": [1]}
    assert freshness2 == "cached"
    assert len(calls) == 1


def test_wait_timeout_raises_without_cache(tmp_path):
    db = tmp_path / "cache.db"
    holder = ProviderCache(db, lease_ttl_s=60)
    waiter = ProviderCache(db, lease_wait_s=0.2)
    key = _key()
    lock = threading.Event()
    release = threading.Event()

    def blocked_fetch() -> dict:
        lock.set()
        release.wait(timeout=3)
        return {"ok": True}

    thread = threading.Thread(
        target=lambda: holder.resolve(
            key, ttl_s=60, stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW, fetch_live=blocked_fetch,
        )
    )
    thread.start()
    lock.wait(timeout=2)
    try:
        with pytest.raises(CacheWaitTimeout):
            waiter.resolve(
                key, ttl_s=60, stale_ttl_s=3600,
                reserve=lambda: QuotaDecision.ALLOW, fetch_live=lambda: {"x": 1},
            )
    finally:
        release.set()
        thread.join()


def test_degrade_serves_stale_or_raises(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"properties": [1]}, ttl_s=0, stale_ttl_s=3600)
    payload, freshness = cache.resolve(
        key, ttl_s=60, stale_ttl_s=3600,
        reserve=lambda: QuotaDecision.DEGRADE,
        fetch_live=lambda: {"properties": [2]},
    )
    assert payload == {"properties": [1]}
    assert freshness == "stale"

    other = CacheKey.build("serpapi-google-hotels", "search", {"city": "广州"})
    with pytest.raises(CacheUnavailable):
        cache.resolve(
            other, ttl_s=60, stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.DEGRADE,
            fetch_live=lambda: {"properties": [2]},
        )
