from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urljoin, urlparse

import httpx
import trafilatura

from ..sources.base import SourceError, utc_now

Resolver = Callable[[str, int | None], list[tuple]]


@dataclass
class PageText:
    url: str
    title: str
    text: str
    fetched_at: str


class ArticleFetcher:
    """Fetch one public HTML page and extract readable text (SSRF-safe)."""

    MAX_BYTES = 2_000_000
    MAX_REDIRECTS = 3
    MAX_CHARS = 6000

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        resolver: Resolver = socket.getaddrinfo,
        timeout_s: float = 10.0,
        max_bytes: int = MAX_BYTES,
    ) -> None:
        self.transport = transport
        self.resolver = resolver
        self.timeout_s = timeout_s
        self.max_bytes = max_bytes

    def fetch(self, url: str) -> PageText:
        current = url
        for _ in range(self.MAX_REDIRECTS + 1):
            self._validate(current)
            with httpx.Client(
                follow_redirects=False,
                timeout=self.timeout_s,
                transport=self.transport,
            ) as client:
                response = client.get(
                    current, headers={"User-Agent": "stay-research/0.1"}
                )
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("location")
                if not location:
                    raise SourceError("redirect without location header")
                current = urljoin(current, location)
                continue
            if response.status_code >= 400:
                raise SourceError(f"page fetch failed ({response.status_code})")
            if len(response.content) > self.max_bytes:
                raise SourceError("page response too large")
            html = response.text
            text = (
                trafilatura.extract(
                    html, include_comments=False, include_tables=False
                )
                or ""
            ).strip()
            if not text:
                raise SourceError("no article text extracted")
            return PageText(
                url=current,
                title=_page_title(html),
                text=text[: self.MAX_CHARS],
                fetched_at=utc_now(),
            )
        raise SourceError("too many redirects")

    def _validate(self, url: str) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise SourceError(f"blocked URL scheme: {parsed.scheme!r}")
        if not parsed.hostname:
            raise SourceError("missing hostname")
        if parsed.username or parsed.password:
            raise SourceError("credentials in URL are not allowed")
        if not self._is_public(parsed.hostname):
            raise SourceError(f"blocked private address: {parsed.hostname}")

    def _is_public(self, host: str) -> bool:
        try:
            infos = self.resolver(host, None)
        except OSError as exc:
            raise SourceError(f"cannot resolve host: {host}") from exc
        addresses = [str(info[4][0]) for info in infos if info[4]]
        if not addresses:
            raise SourceError(f"cannot resolve host: {host}")
        try:
            return all(ipaddress.ip_address(addr).is_global for addr in addresses)
        except ValueError as exc:
            raise SourceError(f"invalid resolved address: {addresses}") from exc


def _page_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, flags=re.S | re.I)
    if not match:
        return ""
    text = re.sub(r"<[^>]+>", "", match.group(1))
    return re.sub(r"\s+", " ", text).strip()
