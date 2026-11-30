"""Canonical cache keys for provider responses.

Canonicalization rules (JSON-compatible data only; pickle is never used):

- Strings are normalized to Unicode NFC; dict keys are stringified and then
  NFC-normalized too, so equivalent spellings map to one key.
- ``bool`` is handled before ``int``, so ``True``/``False`` are never coerced
  to ``1``/``0``.
- Integral floats collapse to ``int``; other floats are rounded to 12
  significant digits. Non-finite floats (``nan``/``inf``) raise ``TypeError``.
- Dicts are emitted sorted by normalized key; duplicate normalized keys
  (e.g. ``1`` and ``"1"``, or NFC/NFD spellings of the same string) raise
  ``TypeError`` instead of silently overwriting.
- Lists and tuples become lists; any other type raises ``TypeError``.

Serialization goes through ``stay_agent.sources.base.canonical_json``
(compact, UTF-8-preserving, sorted keys): both the key preimage and the stored
payloads are canonical JSON. ``ProviderCache`` is a SQLite store for payloads
with TTL and stale windows. Changing any of these rules must be accompanied by
a bump of ``CACHE_SCHEMA_VERSION``.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import threading
import time
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

from ..sources.base import SourceError, canonical_json
from .quota import QuotaDecision

CACHE_NAMESPACE = "stay-agent.provider-cache"
CACHE_SCHEMA_VERSION = 1


def _canonical_value(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError(f"non-finite cache arg is not supported: {value!r}")
        rounded = float(format(value, ".12g"))
        return int(rounded) if rounded.is_integer() else rounded
    if isinstance(value, (list, tuple)):
        return [_canonical_value(item) for item in value]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            norm_key = unicodedata.normalize("NFC", str(key))
            if norm_key in normalized:
                raise TypeError(
                    f"duplicate cache arg key after normalization: {norm_key!r}"
                )
            normalized[norm_key] = _canonical_value(item)
        return {key: normalized[key] for key in sorted(normalized)}
    raise TypeError(f"unsupported cache arg type: {type(value).__name__}")


def canonical_args(args: dict[str, Any]) -> str:
    return canonical_json(_canonical_value(args))


@dataclass(frozen=True)
class CacheKey:
    provider: str
    operation: str
    version: int
    args_json: str
    digest: str

    @property
    def namespace(self) -> str:
        return CACHE_NAMESPACE

    @classmethod
    def build(
        cls,
        provider: str,
        operation: str,
        args: dict[str, Any],
        version: int = CACHE_SCHEMA_VERSION,
    ) -> "CacheKey":
        normalized_args = _canonical_value(args)
        args_json = canonical_json(normalized_args)
        preimage = canonical_json(
            {
                "args": normalized_args,
                "ns": CACHE_NAMESPACE,
                "op": operation,
                "provider": provider,
                "v": version,
            }
        )
        digest = hashlib.sha256(preimage.encode("utf-8")).hexdigest()
        return cls(
            provider=provider,
            operation=operation,
            version=version,
            args_json=args_json,
            digest=digest,
        )


MAX_PAYLOAD_BYTES = 2_000_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache_entries (
    key_hash TEXT PRIMARY KEY,
    namespace TEXT NOT NULL,
    provider TEXT NOT NULL,
    operation TEXT NOT NULL,
    args_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    stale_until TEXT NOT NULL,
    last_hit_at TEXT,
    hit_count INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_cache_entries_provider ON cache_entries(provider);
CREATE TABLE IF NOT EXISTS cache_leases (
    key_hash TEXT PRIMARY KEY,
    owner TEXT NOT NULL,
    expires_at TEXT NOT NULL
);
"""


@dataclass(frozen=True)
class CacheHit:
    """A cache lookup result: payload plus freshness metadata."""

    payload: dict[str, Any]
    fresh: bool
    stale: bool
    created_at: str
    expires_at: str
    stale_until: str


class CacheError(SourceError):
    """Cache/single-flight failure."""


class CacheWaitTimeout(CacheError):
    """Another worker holds the refresh lease and no cache appeared in time."""


class CacheUnavailable(CacheError):
    """Quota says degrade and there is no fresh or stale entry to serve."""

    def __init__(self, key: CacheKey, decision: QuotaDecision) -> None:
        super().__init__(
            f"no usable cache for {key.provider}:{key.operation} (quota {decision})"
        )
        self.decision = decision


class ProviderCache:
    """SQLite-backed provider payload cache with TTL and stale windows."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        lease_wait_s: float = 10.0,
        lease_ttl_s: float = 60.0,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.lease_wait_s = lease_wait_s
        self.lease_ttl_s = lease_ttl_s
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()
        self._overflow_lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            raise ValueError(
                "ProviderCache clock must return timezone-aware datetimes"
            )
        return now.astimezone(timezone.utc)

    def _delete(self, conn: sqlite3.Connection, key_hash: str) -> None:
        conn.execute("DELETE FROM cache_entries WHERE key_hash=?", (key_hash,))

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
        finally:
            conn.close()

    def put(
        self,
        key: CacheKey,
        payload: dict[str, Any],
        *,
        ttl_s: int,
        stale_ttl_s: int,
    ) -> None:
        payload_json = canonical_json(payload)
        if len(payload_json.encode("utf-8")) > MAX_PAYLOAD_BYTES:
            return
        now = self._now()
        created = now.isoformat()
        expires = (now + timedelta(seconds=ttl_s)).isoformat()
        stale_until = (now + timedelta(seconds=stale_ttl_s)).isoformat()
        conn = self._connect()
        try:
            conn.execute(
                """
                INSERT INTO cache_entries (
                    key_hash, namespace, provider, operation, args_json,
                    payload_json, payload_sha256, schema_version,
                    created_at, expires_at, stale_until, last_hit_at, hit_count
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL,0)
                ON CONFLICT(key_hash) DO UPDATE SET
                    payload_json=excluded.payload_json,
                    payload_sha256=excluded.payload_sha256,
                    schema_version=excluded.schema_version,
                    created_at=excluded.created_at,
                    expires_at=excluded.expires_at,
                    stale_until=excluded.stale_until
                """,
                (
                    key.digest,
                    key.namespace,
                    key.provider,
                    key.operation,
                    key.args_json,
                    payload_json,
                    hashlib.sha256(payload_json.encode("utf-8")).hexdigest(),
                    CACHE_SCHEMA_VERSION,
                    created,
                    expires,
                    stale_until,
                ),
            )
            conn.execute(
                "DELETE FROM cache_entries WHERE stale_until < ?", (created,)
            )
        finally:
            conn.close()

    def get(self, key: CacheKey) -> CacheHit | None:
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM cache_entries WHERE key_hash=?", (key.digest,)
            ).fetchone()
            if row is None:
                return None
            if row["schema_version"] != CACHE_SCHEMA_VERSION:
                self._delete(conn, key.digest)
                return None
            payload_json = row["payload_json"]
            payload_sha = hashlib.sha256(payload_json.encode("utf-8")).hexdigest()
            if payload_sha != row["payload_sha256"]:
                self._delete(conn, key.digest)
                return None
            try:
                payload = json.loads(payload_json)
            except ValueError:
                self._delete(conn, key.digest)
                return None
            if not isinstance(payload, dict):
                self._delete(conn, key.digest)
                return None
            now = self._now()
            expires = datetime.fromisoformat(row["expires_at"])
            stale_until = datetime.fromisoformat(row["stale_until"])
            fresh = now < expires
            stale = (not fresh) and now < stale_until
            if not fresh and not stale:
                self._delete(conn, key.digest)
                return None
            conn.execute(
                "UPDATE cache_entries SET last_hit_at=?, hit_count=hit_count+1 WHERE key_hash=?",
                (now.isoformat(), key.digest),
            )
            return CacheHit(
                payload=payload,
                fresh=fresh,
                stale=stale,
                created_at=row["created_at"],
                expires_at=row["expires_at"],
                stale_until=row["stale_until"],
            )
        finally:
            conn.close()

    def stats(self) -> dict[str, int]:
        now = self._now().isoformat()
        conn = self._connect()
        try:
            row = conn.execute(
                """
                SELECT COUNT(*) AS entries,
                       SUM(CASE WHEN expires_at > ? THEN 1 ELSE 0 END) AS fresh,
                       SUM(CASE WHEN expires_at <= ? AND stale_until > ? THEN 1 ELSE 0 END) AS stale
                FROM cache_entries
                """,
                (now, now, now),
            ).fetchone()
        finally:
            conn.close()
        return {
            "entries": int(row["entries"] or 0),
            "fresh": int(row["fresh"] or 0),
            "stale": int(row["stale"] or 0),
        }

    def _lock_for(self, digest: str) -> threading.Lock:
        with self._locks_guard:
            if digest not in self._locks and len(self._locks) >= 4096:
                return self._overflow_lock
            return self._locks.setdefault(digest, threading.Lock())

    def _try_lease(self, key_hash: str, owner: str) -> bool:
        now = self._now()
        expires = (now + timedelta(seconds=self.lease_ttl_s)).isoformat()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "DELETE FROM cache_leases WHERE key_hash=? AND expires_at < ?",
                (key_hash, now.isoformat()),
            )
            try:
                conn.execute(
                    "INSERT INTO cache_leases (key_hash, owner, expires_at) VALUES (?,?,?)",
                    (key_hash, owner, expires),
                )
            except sqlite3.IntegrityError:
                conn.execute("ROLLBACK")
                return False
            conn.execute("COMMIT")
            return True
        finally:
            conn.close()

    def _release_lease(self, key_hash: str, owner: str) -> None:
        conn = self._connect()
        try:
            conn.execute(
                "DELETE FROM cache_leases WHERE key_hash=? AND owner=?",
                (key_hash, owner),
            )
        finally:
            conn.close()

    @contextmanager
    def single_flight(self, key: CacheKey) -> Iterator[bool]:
        """Hold a per-key process lock plus a cross-process SQLite lease."""
        lock = self._lock_for(key.digest)
        with lock:
            owner = f"{os.getpid()}:{threading.get_ident()}:{uuid.uuid4().hex}"
            deadline = time.monotonic() + self.lease_wait_s
            while not self._try_lease(key.digest, owner):
                if time.monotonic() >= deadline:
                    yield False
                    return
                time.sleep(0.05)
            try:
                yield True
            finally:
                self._release_lease(key.digest, owner)

    def resolve(
        self,
        key: CacheKey,
        *,
        ttl_s: int,
        stale_ttl_s: int,
        reserve: Callable[[], QuotaDecision],
        fetch_live: Callable[[], dict[str, Any]],
    ) -> tuple[dict[str, Any], str]:
        """Return (payload, "live"|"cached"|"stale") honoring quota decisions."""
        hit = self.get(key)
        if hit is not None and hit.fresh:
            return hit.payload, "cached"
        with self.single_flight(key) as acquired:
            hit = self.get(key)
            if hit is not None and hit.fresh:
                return hit.payload, "cached"
            if not acquired:
                if hit is not None and hit.stale:
                    return hit.payload, "stale"
                raise CacheWaitTimeout(
                    f"cache refresh timed out for {key.provider}:{key.operation}"
                )
            decision = reserve()
            if decision == QuotaDecision.ALLOW:
                payload = fetch_live()
                self.put(key, payload, ttl_s=ttl_s, stale_ttl_s=stale_ttl_s)
                return payload, "live"
            if hit is not None and hit.stale:
                return hit.payload, "stale"
            raise CacheUnavailable(key, decision)
