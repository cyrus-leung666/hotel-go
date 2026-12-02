from __future__ import annotations

import logging
from enum import Enum
from typing import Any, Callable, ClassVar, Literal, TypeVar

from ...sources.base import (
    ConfigurationError,
    SnapshotStore,
    SourceError,
    snapshot_key,
)
from ..cache import (
    CacheBackendError,
    CacheKey,
    CacheUnavailable,
    ProviderCache,
)
from ..quota import QuotaDecision, QuotaExhausted, QuotaLedger

T = TypeVar("T")

logger = logging.getLogger(__name__)

QUOTA_EXHAUSTED_NEXT_ACTION = "本月额度已用完，可稍后重试或切换演示模式"

ADAPTER_REGISTRY: dict[str, type["CachedAdapter"]] = {}


class Freshness(str, Enum):
    LIVE = "live"
    CACHED = "cached"
    STALE = "stale"


class CachedAdapter:
    """Base class for provider adapters with snapshots, quota and cache.

    Subclasses declare ``provider_name``, ``snapshot_source``, ``operations``
    and ``cache_ttl_s``; they are registered in ``ADAPTER_REGISTRY`` at class
    creation and duplicate ``provider_name`` values are rejected.

    ``_cached`` selects one of four modes, in precedence order:

    1. replay: a ``store`` with ``record=False`` serves the recorded payload;
       no quota is consumed and the cache is untouched.
    2. record: a ``store`` with ``record=True`` reserves quota, fetches live,
       then persists the payload to the store.
    3. no-cache/bypass: no ``cache`` or ``cache_mode="bypass"`` reserves quota
       and fetches live.
    4. cache: ``ProviderCache.resolve`` returns fresh ("cached") or stale
       ("stale") data, or reserves quota and fetches live on a miss.

    Exception contract: a provider ``SourceError`` during a refresh is served
    from a stale cache hit when possible; ``ConfigurationError`` (local
    misconfiguration such as a missing key) is re-raised and the reserved
    quota unit is refunded. ``CacheUnavailable`` is translated to
    ``QuotaExhausted`` (``retryable`` is false and ``next_action`` is set);
    ``CacheWaitTimeout`` propagates unchanged. ``CacheBackendError`` degrades:
    a readable fresh/stale entry is served without consuming quota, otherwise
    quota is reserved, data is fetched live and the result is re-cached. A
    payload rejected by ``parse`` with ``SourceError``/``ValueError``/
    ``TypeError``/``KeyError`` is evicted before that error propagates;
    unexpected parser failures propagate without eviction.
    """

    provider_name: ClassVar[str]
    snapshot_source: ClassVar[str]
    operations: ClassVar[tuple[str, ...]]
    cache_ttl_s: ClassVar[int]
    stale_ttl_s: ClassVar[int] = 7 * 24 * 3600
    cache_version: ClassVar[int] = 1
    quota_provider: ClassVar[str | None] = None

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        provider_name = getattr(cls, "provider_name", None)
        if not isinstance(provider_name, str) or not provider_name:
            raise TypeError(
                f"{cls.__name__}.provider_name must be a non-empty str"
            )
        snapshot_source = getattr(cls, "snapshot_source", None)
        if not isinstance(snapshot_source, str) or not snapshot_source:
            raise TypeError(
                f"{cls.__name__}.snapshot_source must be a non-empty str"
            )
        operations = getattr(cls, "operations", None)
        if (
            not isinstance(operations, tuple)
            or not operations
            or not all(isinstance(op, str) and op for op in operations)
        ):
            raise TypeError(
                f"{cls.__name__}.operations must be a non-empty tuple "
                "of non-empty str"
            )
        cache_ttl_s = getattr(cls, "cache_ttl_s", None)
        if type(cache_ttl_s) is not int or cache_ttl_s < 0:
            raise TypeError(
                f"{cls.__name__}.cache_ttl_s must be a non-negative int"
            )
        stale_ttl_s = getattr(cls, "stale_ttl_s", None)
        if type(stale_ttl_s) is not int or stale_ttl_s < cache_ttl_s:
            raise TypeError(
                f"{cls.__name__}.stale_ttl_s must be an int >= cache_ttl_s"
            )
        if provider_name in ADAPTER_REGISTRY:
            raise TypeError(f"duplicate adapter provider_name {provider_name!r}")
        ADAPTER_REGISTRY[provider_name] = cls

    def __init__(
        self,
        *,
        store: SnapshotStore | None = None,
        cache: ProviderCache | None = None,
        quota: QuotaLedger | None = None,
        cache_mode: Literal["live", "bypass"] = "live",
    ) -> None:
        if cache_mode not in ("live", "bypass"):
            raise ValueError(
                f"unsupported cache_mode {cache_mode!r}; expected 'live' or 'bypass'"
            )
        self.store = store
        self.cache = cache
        self.quota = quota
        self.cache_mode = cache_mode

    def _reserve(self, operation: str) -> QuotaDecision:
        if self.quota is None or not self.quota_provider:
            return QuotaDecision.ALLOW
        return self.quota.reserve(self.quota_provider)

    def _reserve_or_raise(self, operation: str) -> None:
        if self._reserve(operation) != QuotaDecision.ALLOW:
            raise QuotaExhausted(
                self.provider_name,
                next_action=QUOTA_EXHAUSTED_NEXT_ACTION,
            )

    def _refund_reservation(self) -> None:
        if self.quota is None or not self.quota_provider:
            return
        self.quota.refund(self.quota_provider)

    def _fetch_reserved(self, fetch_live: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """Fetch after a reservation, refunding preflight configuration errors."""
        try:
            return fetch_live()
        except ConfigurationError:
            self._refund_reservation()
            raise

    def _parse_cached(
        self,
        key: CacheKey,
        payload: dict[str, Any],
        freshness: Freshness,
        parse: Callable[[dict[str, Any], Freshness], T],
    ) -> T:
        """Parse a cache-sourced payload, evicting it when rejected.

        Only ``SourceError``/``ValueError``/``TypeError``/``KeyError`` mark
        the stored payload as unusable; unexpected parser failures propagate
        without deleting the entry.
        """
        try:
            return parse(payload, freshness)
        except (SourceError, ValueError, TypeError, KeyError):
            self.cache.delete(key)
            raise

    def _cached(
        self,
        operation: str,
        args: dict[str, Any],
        fetch_live: Callable[[], dict[str, Any]],
        parse: Callable[[dict[str, Any], Freshness], T],
    ) -> T:
        """Resolve one operation using the mode precedence documented above.

        Replay/record snapshots win when a ``store`` is configured; then
        ``cache_mode="bypass"`` or a missing cache falls back to a quota-gated
        live fetch; otherwise ``ProviderCache.resolve`` serves fresh/stale data
        or fetches live on a miss.
        """
        if operation not in self.operations:
            raise ValueError(
                f"{self.provider_name} does not declare operation {operation!r}"
            )

        if self.store is not None and not self.store.record:
            payload = self.store.get(
                snapshot_key(self.snapshot_source, operation, args)
            )
            return parse(payload, Freshness.LIVE)

        if self.store is not None and self.store.record:
            self._reserve_or_raise(operation)
            payload = self._fetch_reserved(fetch_live)
            self.store.put(
                snapshot_key(self.snapshot_source, operation, args), payload
            )
            return parse(payload, Freshness.LIVE)

        if self.cache is None or self.cache_mode == "bypass":
            self._reserve_or_raise(operation)
            return parse(self._fetch_reserved(fetch_live), Freshness.LIVE)

        key = CacheKey.build(
            self.provider_name, operation, args, self.cache_version
        )
        try:
            payload, freshness = self.cache.resolve(
                key,
                ttl_s=self.cache_ttl_s,
                stale_ttl_s=self.stale_ttl_s,
                reserve=lambda: self._reserve(operation),
                fetch_live=fetch_live,
            )
        except ConfigurationError:
            self._refund_reservation()
            raise
        except CacheUnavailable as exc:
            raise QuotaExhausted(
                self.provider_name,
                next_action=QUOTA_EXHAUSTED_NEXT_ACTION,
            ) from exc
        except CacheBackendError as exc:
            logger.warning(
                "cache backend unavailable for %s:%s (%s); degrading",
                self.provider_name,
                operation,
                type(exc).__name__,
            )
            hit = self.cache.get(key)
            if hit is not None:
                return self._parse_cached(
                    key,
                    hit.payload,
                    Freshness.CACHED if hit.fresh else Freshness.STALE,
                    parse,
                )
            self._reserve_or_raise(operation)
            payload = self._fetch_reserved(fetch_live)
            self.cache.put(
                key,
                payload,
                ttl_s=self.cache_ttl_s,
                stale_ttl_s=self.stale_ttl_s,
            )
            return self._parse_cached(key, payload, Freshness.LIVE, parse)
        return self._parse_cached(key, payload, Freshness(freshness), parse)
