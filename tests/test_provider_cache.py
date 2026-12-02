from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from stay_agent.product.cache import (
    CacheBackendError,
    CacheKey,
    ProviderCache,
)
from stay_agent.product.quota import QuotaDecision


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


def test_non_text_payload_is_treated_as_corrupt_and_removed(tmp_path):
    # A BLOB payload (external writer/corruption) must self-heal rather than
    # escaping as an AttributeError on ``.encode``.
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    with cache._connect() as conn:
        conn.execute(
            "UPDATE cache_entries SET payload_json = X'00' WHERE key_hash=?",
            (key.digest,),
        )
    assert cache.get(key) is None
    with cache._connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM cache_entries WHERE key_hash=?",
            (key.digest,),
        ).fetchone()
    assert row["n"] == 0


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


class _UpdateFailConnection:
    """Connection proxy that fails only ``UPDATE`` statements."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args):
        if sql.lstrip().upper().startswith("UPDATE"):
            raise sqlite3.OperationalError("disk I/O error")
        return self._conn.execute(sql, *args)

    def close(self) -> None:
        self._conn.close()


def test_transient_backend_error_does_not_delete_entry(tmp_path, monkeypatch):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    original = cache._connect

    def fail_connect(*args, **kwargs):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(cache, "_connect", fail_connect)
    assert cache.get(key) is None

    monkeypatch.setattr(cache, "_connect", original)
    hit = cache.get(key)
    assert hit is not None and hit.fresh
    assert hit.payload == {"ok": True}


class _SelectFailConnection:
    """Connection proxy that fails only ``SELECT`` statements."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args):
        if sql.lstrip().upper().startswith("SELECT"):
            raise sqlite3.OperationalError("disk I/O error")
        return self._conn.execute(sql, *args)

    def close(self) -> None:
        self._conn.close()


def test_select_failure_is_miss_and_preserves_entry(tmp_path, monkeypatch):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    original = cache._connect
    monkeypatch.setattr(
        cache,
        "_connect",
        lambda *args, **kwargs: _SelectFailConnection(
            original(*args, **kwargs)
        ),
    )

    assert cache.get(key) is None

    with original() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM cache_entries WHERE key_hash=?",
            (key.digest,),
        ).fetchone()
    assert row["n"] == 1  # a read failure must not issue a DELETE

    monkeypatch.setattr(cache, "_connect", original)
    hit = cache.get(key)
    assert hit is not None and hit.fresh
    assert hit.payload == {"ok": True}


def test_naive_clock_error_propagates_without_deleting(tmp_path, monkeypatch):
    clock = Clock()
    cache = ProviderCache(tmp_path / "cache.db", clock=clock)
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)

    monkeypatch.setattr(
        cache, "_clock", lambda: datetime(2026, 11, 30, 0, 0)
    )
    with pytest.raises(ValueError):
        cache.get(key)

    monkeypatch.setattr(cache, "_clock", clock)
    hit = cache.get(key)
    assert hit is not None and hit.fresh
    assert hit.payload == {"ok": True}


def test_naive_timestamp_is_treated_as_corrupt_and_removed(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    with cache._connect() as conn:
        conn.execute(
            "UPDATE cache_entries SET expires_at='2026-12-01T00:00:00' "
            "WHERE key_hash=?",
            (key.digest,),
        )
    assert cache.get(key) is None
    with cache._connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM cache_entries WHERE key_hash=?",
            (key.digest,),
        ).fetchone()
    assert row["n"] == 0


def test_non_text_timestamp_is_treated_as_corrupt_and_removed(tmp_path):
    # The schema declares NOT NULL, so a literal SQL NULL cannot be stored;
    # a BLOB exercises the same TypeError path as a missing timestamp.
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    with cache._connect() as conn:
        conn.execute(
            "UPDATE cache_entries SET expires_at=x'00' WHERE key_hash=?",
            (key.digest,),
        )
    assert cache.get(key) is None
    with cache._connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM cache_entries WHERE key_hash=?",
            (key.digest,),
        ).fetchone()
    assert row["n"] == 0


def test_hit_count_update_failure_still_serves_hit(tmp_path, monkeypatch):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)
    original = cache._connect
    monkeypatch.setattr(
        cache,
        "_connect",
        lambda *args, **kwargs: _UpdateFailConnection(
            original(*args, **kwargs)
        ),
    )

    hit = cache.get(key)
    assert hit is not None and hit.fresh
    assert hit.payload == {"ok": True}

    monkeypatch.setattr(cache, "_connect", original)
    with cache._connect() as conn:
        row = conn.execute(
            "SELECT hit_count FROM cache_entries WHERE key_hash=?",
            (key.digest,),
        ).fetchone()
    assert row is not None and row["hit_count"] == 0


def test_lease_backend_error_raises_cache_backend_error(
    tmp_path, monkeypatch
):
    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    original = cache._connect

    def fail_lease_connect(*args, **kwargs):
        if "busy_timeout_ms" in kwargs:
            raise sqlite3.OperationalError("disk I/O error")
        return original(*args, **kwargs)

    monkeypatch.setattr(cache, "_connect", fail_lease_connect)
    reserved: list[int] = []
    fetched: list[int] = []

    def reserve() -> QuotaDecision:
        reserved.append(1)
        return QuotaDecision.ALLOW

    with pytest.raises(CacheBackendError):
        cache.resolve(
            key,
            ttl_s=60,
            stale_ttl_s=3600,
            reserve=reserve,
            fetch_live=lambda: fetched.append(1) or {"ok": True},
        )
    assert reserved == []
    assert fetched == []


def test_stats_ignores_rows_past_stale_window(tmp_path):
    clock = Clock()
    cache = ProviderCache(tmp_path / "cache.db", clock=clock)
    dead = CacheKey.build("bocha", "web-search", {"query": "dead"})
    live = CacheKey.build("bocha", "web-search", {"query": "live"})
    cache.put(dead, {"n": 1}, ttl_s=60, stale_ttl_s=120)
    cache.put(live, {"n": 2}, ttl_s=3600, stale_ttl_s=86400)
    clock.advance(minutes=30)

    stats = cache.stats()

    assert stats == {"entries": 1, "fresh": 1, "stale": 0}


def test_readonly_cache_does_not_create_schema(tmp_path):
    db = tmp_path / "cache.db"
    sqlite3.connect(db).close()
    cache = ProviderCache(db, readonly=True)

    with pytest.raises(sqlite3.Error):
        cache.stats(strict=True)

    with sqlite3.connect(db) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert tables == set()


def test_hit_count_update_does_not_block_on_write_lock(tmp_path):
    import time

    cache = ProviderCache(tmp_path / "cache.db")
    key = _key()
    cache.put(key, {"ok": True}, ttl_s=3600, stale_ttl_s=3600)

    holder = sqlite3.connect(cache.db_path, isolation_level=None)
    holder.execute("BEGIN IMMEDIATE")
    holder.execute("UPDATE cache_entries SET hit_count = hit_count")
    started = time.monotonic()
    try:
        hit = cache.get(key)
    finally:
        holder.rollback()
        holder.close()
    elapsed = time.monotonic() - started

    assert hit is not None and hit.fresh
    assert elapsed < 1.0


def test_put_rejects_stale_window_shorter_than_ttl(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    with pytest.raises(ValueError, match="stale_ttl_s"):
        cache.put(_key(), {"ok": True}, ttl_s=60, stale_ttl_s=30)
