from __future__ import annotations

import ipaddress
import re
import socket
from dataclasses import asdict, dataclass
from html import unescape
from typing import Callable
from urllib.parse import urljoin, urlparse

import httpx
import trafilatura

from ..sources.base import SourceError, utc_now
from .adapters.base import CachedAdapter
from .cache import ProviderCache
from .quota import QuotaLedger

Resolver = Callable[[str, int | None], list[tuple]]

_REDIRECT_STATUSES = (301, 302, 303, 307, 308)
_ALLOWED_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "text/plain"}


@dataclass
class PageText:
    url: str
    title: str
    text: str
    fetched_at: str
    final_url: str = ""


class ArticleFetcher(CachedAdapter):
    """Fetch one public HTML page and extract readable text (SSRF-safe)."""

    provider_name = "article"
    snapshot_source = "article-page"
    operations = ("fetch",)
    cache_ttl_s = 24 * 3600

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
        cache: ProviderCache | None = None,
        quota: QuotaLedger | None = None,
        cache_mode: str = "live",
    ) -> None:
        super().__init__(cache=cache, quota=quota, cache_mode=cache_mode)
        self.transport = transport
        self.resolver = resolver
        self.timeout_s = timeout_s
        self.max_bytes = max_bytes

    def fetch(self, url: str) -> PageText:
        return self._cached(
            "fetch",
            {"url": url},
            lambda: asdict(self._fetch_live(url)),
            lambda payload, _freshness: PageText(**payload),
        )

    def _fetch_live(self, url: str) -> PageText:
        original_url = url
        current = url
        for _ in range(self.MAX_REDIRECTS + 1):
            self._validate(current)
            try:
                with httpx.Client(
                    follow_redirects=False,
                    timeout=self.timeout_s,
                    transport=self.transport,
                    trust_env=False,
                ) as client:
                    with client.stream(
                        "GET", current, headers=self._request_headers()
                    ) as response:
                        if response.status_code in _REDIRECT_STATUSES:
                            location = response.headers.get("location")
                            if not location:
                                raise SourceError(
                                    "redirect without location header"
                                )
                            current = urljoin(current, location)
                            continue
                        if response.status_code >= 400:
                            raise SourceError(
                                f"page fetch failed ({response.status_code})"
                            )
                        self._ensure_public_peer(response)
                        self._check_content_type(response)
                        body = self._read_body(response)
                        html = body.decode(
                            response.charset_encoding or "utf-8",
                            errors="replace",
                        )
                        text = (
                            trafilatura.extract(
                                bytes(body),
                                include_comments=False,
                                include_tables=False,
                            )
                            or ""
                        ).strip()
                        if not text:
                            raise SourceError("no article text extracted")
                        return PageText(
                            url=original_url,
                            title=_page_title(html),
                            text=text[: self.MAX_CHARS],
                            fetched_at=utc_now(),
                            final_url=current,
                        )
            except SourceError:
                raise
            except (
                httpx.HTTPError,
                ValueError,
                UnicodeError,
                LookupError,
            ) as exc:
                raise SourceError(f"page fetch failed: {exc}") from exc
        raise SourceError("too many redirects")

    @staticmethod
    def _request_headers() -> dict[str, str]:
        return {
            "User-Agent": "stay-research/0.1",
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
        }

    def _check_content_type(self, response: httpx.Response) -> None:
        raw = response.headers.get("content-type")
        if not raw:
            return
        base = raw.split(";", 1)[0].strip().lower()
        if base not in _ALLOWED_CONTENT_TYPES:
            raise SourceError(f"unsupported content type: {base}")

    def _read_body(self, response: httpx.Response) -> bytearray:
        declared = response.headers.get("content-length")
        if declared is not None:
            try:
                declared_size = int(declared)
            except ValueError as exc:
                raise SourceError(
                    f"invalid content-length header: {declared!r}"
                ) from exc
            if declared_size > self.max_bytes:
                raise SourceError("page response too large")
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > self.max_bytes:
                raise SourceError("page response too large")
        return body

    def _ensure_public_peer(self, response: httpx.Response) -> None:
        # Defence in depth against DNS rebinding: the resolver check runs
        # before the request (and again on every redirect), but a hostile DNS
        # server could rebind between that check and the actual connect.
        # Inspecting the connected peer narrows that window. A residual TOCTOU
        # risk remains, so deployment must enforce egress filtering at the
        # network layer; SNI/address pinning is intentionally out of scope.
        stream = response.extensions.get("network_stream")
        if stream is None:
            return
        try:
            addr = stream.get_extra_info("server_addr")
        except Exception:  # noqa: BLE001 - transport may not expose it
            return
        if not addr:
            return
        host = addr[0] if isinstance(addr, tuple) else str(addr)
        try:
            ip = ipaddress.ip_address(str(host).split("%")[0])
        except ValueError as exc:
            raise SourceError(f"invalid peer address: {host}") from exc
        if not ip.is_global:
            raise SourceError(f"blocked non-public peer address: {host}")

    def _validate(self, url: str) -> None:
        try:
            parsed = urlparse(url)
            scheme = parsed.scheme
            hostname = parsed.hostname
            username = parsed.username
            password = parsed.password
        except ValueError as exc:
            raise SourceError(f"invalid URL: {url!r}") from exc
        if scheme not in ("http", "https"):
            raise SourceError(f"blocked URL scheme: {scheme!r}")
        if not hostname:
            raise SourceError("missing hostname")
        if username or password:
            raise SourceError("credentials in URL are not allowed")
        if not self._is_public(hostname):
            raise SourceError(f"blocked private address: {hostname}")

    def _is_public(self, host: str) -> bool:
        try:
            infos = self.resolver(host, None)
        except (OSError, UnicodeError) as exc:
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
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:200]
