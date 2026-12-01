from __future__ import annotations

from enum import Enum
from typing import Any, Callable, ClassVar, TypeVar

from ...sources.base import SnapshotStore, snapshot_key
from ..cache import CacheKey, CacheUnavailable, ProviderCache
from ..quota import QuotaDecision, QuotaExhausted, QuotaLedger

T = TypeVar("T")

ADAPTER_REGISTRY: dict[str, type["CachedAdapter"]] = {}


class Freshness(str, Enum):
    LIVE = "live"
    CACHED = "cached"
    STALE = "stale"


class CachedAdapter:
    provider_name: ClassVar[str]
    snapshot_source: ClassVar[str]
    operations: ClassVar[tuple[str, ...]]
    cache_ttl_s: ClassVar[int]
    stale_ttl_s: ClassVar[int] = 7 * 24 * 3600
    cache_version: ClassVar[int] = 1
    quota_provider: ClassVar[str | None] = None

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for attr in ("provider_name", "snapshot_source", "operations", "cache_ttl_s"):
            if not hasattr(cls, attr):
                raise TypeError(f"{cls.__name__} must define {attr}")
        if not isinstance(cls.operations, tuple) or not cls.operations:
            raise TypeError(f"{cls.__name__}.operations must be a non-empty tuple")
        if cls.provider_name in ADAPTER_REGISTRY:
            raise TypeError(f"duplicate adapter provider_name {cls.provider_name!r}")
        ADAPTER_REGISTRY[cls.provider_name] = cls

    def __init__(
        self,
        *,
        store: SnapshotStore | None = None,
        cache: ProviderCache | None = None,
        quota: QuotaLedger | None = None,
        cache_mode: str = "live",
    ) -> None:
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
                next_action="本月额度已用完，可稍后重试或切换演示模式",
            )

    def _cached(
        self,
        operation: str,
        args: dict[str, Any],
        fetch_live: Callable[[], dict[str, Any]],
        parse: Callable[[dict[str, Any], Freshness], T],
    ) -> T:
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
            payload = fetch_live()
            self.store.put(
                snapshot_key(self.snapshot_source, operation, args), payload
            )
            return parse(payload, Freshness.LIVE)

        if self.cache is None or self.cache_mode == "bypass":
            self._reserve_or_raise(operation)
            return parse(fetch_live(), Freshness.LIVE)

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
        except CacheUnavailable as exc:
            raise QuotaExhausted(
                self.provider_name,
                next_action="本月额度已用完，可稍后重试或切换演示模式",
            ) from exc
        return parse(payload, Freshness(freshness))
