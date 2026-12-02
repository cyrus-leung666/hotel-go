from __future__ import annotations

import hashlib
from typing import Any, Protocol

import httpx

from ..sources.base import (
    ConfigurationError,
    SnapshotStore,
    SourceError,
    fetch_json,
    utc_now,
)
from .adapters.base import CachedAdapter
from .cache import ProviderCache
from .models import WebResult
from .quota import QuotaLedger


class WebSearchProvider(Protocol):
    def search(
        self, query: str, *, count: int = 5, freshness: str = "noLimit"
    ) -> list[WebResult]: ...


class BochaSearch(CachedAdapter):
    """博查 Web Search (POST /v1/web-search)."""

    provider_name = "bocha"
    snapshot_source = "bocha"
    operations = ("web-search",)
    cache_ttl_s = 24 * 3600
    quota_provider = "bocha"

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.bocha.cn",
        store: SnapshotStore | None = None,
        cache: ProviderCache | None = None,
        quota: QuotaLedger | None = None,
        cache_mode: str = "live",
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 20.0,
        retries: int = 1,
    ) -> None:
        super().__init__(store=store, cache=cache, quota=quota, cache_mode=cache_mode)
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.transport = transport
        self.timeout_s = timeout_s
        self.retries = retries

    def search(
        self,
        query: str,
        *,
        count: int = 5,
        freshness: str = "noLimit",
    ) -> list[WebResult]:
        args = {"query": query, "count": count, "freshness": freshness}
        return self._cached(
            "web-search",
            args,
            lambda: self._fetch(query, count, freshness),
            lambda payload, _: self._parse(payload, query, count),
        )

    def _fetch(self, query: str, count: int, freshness: str) -> dict[str, Any]:
        if not self.api_key:
            raise ConfigurationError("BOCHA_API_KEY is not configured")
        payload = fetch_json(
            f"{self.base_url}/v1/web-search",
            json_body={
                "query": query,
                "count": count,
                "summary": True,
                "freshness": freshness,
            },
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            transport=self.transport,
            timeout_s=self.timeout_s,
            retries=self.retries,
        )
        code = payload.get("code")
        if str(code) != "200":
            raise SourceError(f"bocha error {code}: {payload.get('msg')}")
        # Validate before returning so a malformed 200 response is never
        # written to the provider cache (which would poison it for 24h).
        self._validate_shape(payload)
        return {**payload, "_stay_fetched_at": utc_now()}

    @staticmethod
    def _validate_shape(payload: dict[str, Any]) -> None:
        data = payload.get("data")
        if data is not None and not isinstance(data, dict):
            raise SourceError("unexpected bocha response: data is not an object")
        if data is None:
            return
        web_pages = data.get("webPages")
        if web_pages is not None and not isinstance(web_pages, dict):
            raise SourceError("unexpected bocha response: webPages is not an object")
        if web_pages is None:
            return
        values = web_pages.get("value")
        if values is not None and not isinstance(values, list):
            raise SourceError("unexpected bocha response: webPages.value is not a list")

    def _parse(self, payload: dict[str, Any], query: str, count: int) -> list[WebResult]:
        self._validate_shape(payload)
        data = payload.get("data")
        if data is None:
            return []
        web_pages = data.get("webPages")
        if web_pages is None:
            return []
        values = web_pages.get("value")
        if values is None:
            return []
        # Non-hotel providers must keep the original fetch timestamp across
        # cache/stale hits (design §6); older snapshots lack the private key
        # and fall back to the current time.
        fetched_at = payload.get("_stay_fetched_at") or utc_now()
        results: list[WebResult] = []
        for item in values:
            if len(results) >= count:
                break
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            title = str(item.get("name") or "")
            digest = hashlib.sha1(f"{title}|{url}".encode("utf-8")).hexdigest()[:12]
            results.append(
                WebResult(
                    id=f"web-{digest}",
                    title=title,
                    url=url,
                    snippet=str(item.get("snippet") or ""),
                    summary=str(item.get("summary") or ""),
                    site_name=str(item.get("siteName") or ""),
                    published_at=str(item.get("datePublished") or ""),
                    fetched_at=fetched_at,
                    query=query,
                )
            )
        return results
