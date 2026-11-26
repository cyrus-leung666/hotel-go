from __future__ import annotations

import hashlib
from typing import Any, Protocol

import httpx

from ..sources.base import (
    SnapshotStore,
    SourceError,
    fetch_json,
    record_or_replay,
    snapshot_key,
    utc_now,
)
from .models import WebResult


class WebSearchProvider(Protocol):
    def search(
        self, query: str, *, count: int = 5, freshness: str = "noLimit"
    ) -> list[WebResult]: ...


class BochaSearch:
    """博查 Web Search (POST /v1/web-search)."""

    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = "https://api.bocha.cn",
        store: SnapshotStore | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = 20.0,
        retries: int = 1,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.store = store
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
        key = snapshot_key("bocha", "web-search", args)
        payload = record_or_replay(
            self.store, key, lambda: self._fetch(query, count, freshness)
        )
        return self._parse(payload, query, count)

    def _fetch(self, query: str, count: int, freshness: str) -> dict[str, Any]:
        if not self.api_key:
            raise SourceError("BOCHA_API_KEY is not configured")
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
        return payload

    def _parse(self, payload: dict[str, Any], query: str, count: int) -> list[WebResult]:
        data = payload.get("data")
        if data is None:
            return []
        if not isinstance(data, dict):
            raise SourceError("unexpected bocha response: data is not an object")
        web_pages = data.get("webPages")
        if web_pages is None:
            return []
        if not isinstance(web_pages, dict):
            raise SourceError("unexpected bocha response: webPages is not an object")
        values = web_pages.get("value")
        if values is None:
            return []
        if not isinstance(values, list):
            raise SourceError("unexpected bocha response: webPages.value is not a list")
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
                    fetched_at=utc_now(),
                    query=query,
                )
            )
        return results
