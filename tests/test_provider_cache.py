from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from stay_agent.product.cache import CacheKey, ProviderCache


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


def _key():
    return CacheKey.build("serpapi-google-hotels", "search", {"city": "上海"})


def test_put_get_fresh_and_stale_window(tmp_path):
    clock = Clock()
    cache = ProviderCache(tmp_path / "cache.db", clock=clock)
    key = _key()
    cache.put(key, {"properties": []}, ttl_s=3600, stale_ttl_s=7 * 86400)

    hit = cache.get(key)
    assert hit is not None and hit.fresh and not hit.stale
    assert hit.payload == {"properties": []}

    clock.advance(hours=2)
    hit = cache.get(key)
    assert hit is not None and not hit.fresh and hit.stale

    with cache._connect() as conn:
        row = conn.execute(
            "SELECT hit_count FROM cache_entries WHERE key_hash=?", (key.digest,)
        ).fetchone()
    assert row["hit_count"] == 2

    clock.advance(days=8)
    assert cache.get(key) is None


def test_key_version_bump_keeps_cache_hit(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = CacheKey.build("serpapi-google-hotels", "search", {"city": "上海"}, version=2)
    cache.put(key, {"properties": [{"id": 1}]}, ttl_s=3600, stale_ttl_s=3600)

    hit = cache.get(key)
    assert hit is not None and hit.fresh
    assert hit.payload == {"properties": [{"id": 1}]}


def test_old_schema_version_self_heals(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    with cache._connect() as conn:
        conn.execute(
            "UPDATE cache_entries SET schema_version=0 WHERE key_hash=?",
            (key.digest,),
        )
    assert cache.get(key) is None
    with cache._connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM cache_entries WHERE key_hash=?", (key.digest,)
        ).fetchone()
    assert row is None


def test_corrupt_payload_self_heals(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    with cache._connect() as conn:
        conn.execute(
            "UPDATE cache_entries SET payload_json='{broken' WHERE key_hash=?",
            (key.digest,),
        )
    assert cache.get(key) is None
    with cache._connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM cache_entries WHERE key_hash=?", (key.digest,)
        ).fetchone()
    assert row is None


def test_oversize_payload_is_rejected(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"blob": "x" * 2_100_000}, ttl_s=3600, stale_ttl_s=3600)
    assert cache.get(key) is None


def test_oversize_put_preserves_existing_entry(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    cache.put(key, {"blob": "x" * 2_100_000}, ttl_s=3600, stale_ttl_s=3600)
    hit = cache.get(key)
    assert hit is not None and hit.payload == {"ok": True}


def test_stats_counts_fresh_and_stale(tmp_path):
    clock = Clock()
    cache = ProviderCache(tmp_path / "cache.db", clock=clock)
    fresh = CacheKey.build("bocha", "web-search", {"query": "a"})
    stale = CacheKey.build("bocha", "web-search", {"query": "b"})
    cache.put(fresh, {"n": 1}, ttl_s=3600, stale_ttl_s=86400)
    cache.put(stale, {"n": 2}, ttl_s=60, stale_ttl_s=86400)
    clock.advance(minutes=30)
    stats = cache.stats()
    assert stats == {"entries": 2, "fresh": 1, "stale": 1}


def test_connect_io_error_degrades_to_miss(tmp_path, monkeypatch):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()

    def fail_connect(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(cache, "_connect", fail_connect)

    assert cache.get(key) is None
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    assert cache.stats() == {"entries": 0, "fresh": 0, "stale": 0}
    cache.delete(key)


def test_corrupt_timestamp_is_treated_as_miss_and_removed(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    with cache._connect() as conn:
        conn.execute(
            "UPDATE cache_entries SET expires_at='not-a-date' WHERE key_hash=?",
            (key.digest,),
        )
    assert cache.get(key) is None
    with cache._connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM cache_entries WHERE key_hash=?",
            (key.digest,),
        ).fetchone()
    assert row["n"] == 0
