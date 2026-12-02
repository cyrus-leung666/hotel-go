from __future__ import annotations

import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

from stay_agent.product.cache import CacheKey, CacheUnavailable, CacheWaitTimeout, ProviderCache
from stay_agent.product.quota import QuotaDecision
from stay_agent.sources.base import ConfigurationError, SourceError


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


def test_same_process_waiter_is_bounded_by_lease_wait(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db", lease_wait_s=0.3)
    key = _key()
    started = threading.Event()

    def slow_fetch() -> dict:
        started.set()
        time.sleep(2.0)
        return {"properties": [1]}

    holder = threading.Thread(
        target=lambda: cache.resolve(
            key, ttl_s=60, stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW, fetch_live=slow_fetch,
        )
    )
    holder.start()
    try:
        assert started.wait(timeout=2)
        begun = time.monotonic()
        with pytest.raises(CacheWaitTimeout):
            cache.resolve(
                key, ttl_s=60, stale_ttl_s=3600,
                reserve=lambda: QuotaDecision.ALLOW,
                fetch_live=lambda: {"properties": [2]},
            )
        assert time.monotonic() - begun < 1.5
    finally:
        holder.join()


def test_busy_database_lease_attempt_times_out_without_operational_error(tmp_path):
    db = tmp_path / "cache.db"
    cache = ProviderCache(db, lease_wait_s=0.3)
    key = _key()
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        raw.execute("BEGIN IMMEDIATE")
        begun = time.monotonic()
        with pytest.raises(CacheWaitTimeout):
            cache.resolve(
                key, ttl_s=60, stale_ttl_s=3600,
                reserve=lambda: QuotaDecision.ALLOW,
                fetch_live=lambda: {"properties": [1]},
            )
        assert time.monotonic() - begun < 2.0
    finally:
        raw.execute("ROLLBACK")
        raw.close()


def test_cross_instance_single_flight_fetches_once(tmp_path):
    db = tmp_path / "cache.db"
    first = ProviderCache(db)
    second = ProviderCache(db)
    key = _key()
    calls: list[int] = []
    results: list[tuple[dict, str]] = []
    results_lock = threading.Lock()
    barrier = threading.Barrier(2)

    def fetch() -> dict:
        calls.append(1)
        time.sleep(0.3)
        return {"properties": [7]}

    def worker(cache: ProviderCache) -> None:
        barrier.wait()
        outcome = cache.resolve(
            key, ttl_s=60, stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW, fetch_live=fetch,
        )
        with results_lock:
            results.append(outcome)

    threads = [
        threading.Thread(target=worker, args=(cache,)) for cache in (first, second)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(calls) == 1
    assert sorted(freshness for _, freshness in results) == ["cached", "live"]
    assert all(payload == {"properties": [7]} for payload, _ in results)


def test_fetch_exception_releases_lease(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db", lease_wait_s=0.5)
    key = _key()

    def boom() -> dict:
        raise RuntimeError("fetch failed")

    with pytest.raises(RuntimeError, match="fetch failed"):
        cache.resolve(
            key, ttl_s=60, stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW, fetch_live=boom,
        )

    payload, freshness = cache.resolve(
        key, ttl_s=60, stale_ttl_s=3600,
        reserve=lambda: QuotaDecision.ALLOW, fetch_live=lambda: {"ok": True},
    )
    assert payload == {"ok": True}
    assert freshness == "live"


def test_expired_lease_is_taken_over(tmp_path):
    db = tmp_path / "cache.db"
    cache = ProviderCache(db, lease_wait_s=0.5)
    key = _key()
    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    raw = sqlite3.connect(db, isolation_level=None)
    try:
        raw.execute(
            "INSERT INTO cache_leases (key_hash, owner, expires_at) VALUES (?,?,?)",
            (key.digest, "dead-process", past),
        )
    finally:
        raw.close()
    calls: list[int] = []

    def fetch() -> dict:
        calls.append(1)
        return {"refreshed": True}

    payload, freshness = cache.resolve(
        key, ttl_s=60, stale_ttl_s=3600,
        reserve=lambda: QuotaDecision.ALLOW, fetch_live=fetch,
    )
    assert payload == {"refreshed": True}
    assert freshness == "live"
    assert len(calls) == 1


def test_stale_entry_returns_immediately_while_refresh_in_progress(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    stale_payload = {"properties": [1]}
    cache.put(key, stale_payload, ttl_s=0, stale_ttl_s=3600)
    started = threading.Event()

    def slow_fetch() -> dict:
        started.set()
        time.sleep(2.0)
        return {"properties": [2]}

    holder = threading.Thread(
        target=lambda: cache.resolve(
            key, ttl_s=60, stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW, fetch_live=slow_fetch,
        )
    )
    holder.start()
    try:
        assert started.wait(timeout=2)
        begun = time.monotonic()
        payload, freshness = cache.resolve(
            key, ttl_s=60, stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW,
            fetch_live=lambda: {"properties": [3]},
        )
        elapsed = time.monotonic() - begun
    finally:
        holder.join()

    assert payload == stale_payload
    assert freshness == "stale"
    assert elapsed < 1.0


def test_provider_error_serves_stale_when_available(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"properties": [1]}, ttl_s=0, stale_ttl_s=3600)

    def fail_fetch() -> dict:
        raise SourceError("upstream timeout")

    payload, freshness = cache.resolve(
        key,
        ttl_s=60,
        stale_ttl_s=3600,
        reserve=lambda: QuotaDecision.ALLOW,
        fetch_live=fail_fetch,
    )

    assert payload == {"properties": [1]}
    assert freshness == "stale"


def test_provider_error_without_stale_propagates(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()

    def fail_fetch() -> dict:
        raise SourceError("upstream timeout")

    with pytest.raises(SourceError, match="upstream timeout"):
        cache.resolve(
            key,
            ttl_s=60,
            stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW,
            fetch_live=fail_fetch,
        )


def test_configuration_error_never_falls_back_to_stale(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"properties": [1]}, ttl_s=0, stale_ttl_s=3600)

    def fail_fetch() -> dict:
        raise ConfigurationError("missing api key")

    with pytest.raises(ConfigurationError, match="missing api key"):
        cache.resolve(
            key,
            ttl_s=60,
            stale_ttl_s=3600,
            reserve=lambda: QuotaDecision.ALLOW,
            fetch_live=fail_fetch,
        )
