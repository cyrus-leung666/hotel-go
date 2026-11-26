import socket

import httpx
import pytest

from stay_agent.product import pagefetch
from stay_agent.product.pagefetch import ArticleFetcher
from stay_agent.sources.base import SourceError


def _public_resolver(host, port):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]


def _blocked_resolver(host, port):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]


def test_rejects_private_address():
    fetcher = ArticleFetcher(resolver=_blocked_resolver)
    with pytest.raises(SourceError, match="private"):
        fetcher.fetch("https://example.com/a")


def test_rejects_non_http_scheme():
    with pytest.raises(SourceError, match="scheme"):
        ArticleFetcher(resolver=_public_resolver).fetch("file:///etc/passwd")


def test_rejects_credentials_in_url():
    with pytest.raises(SourceError, match="credentials"):
        ArticleFetcher(resolver=_public_resolver).fetch("https://user:pass@example.com/a")


def test_extracts_article_text(monkeypatch):
    monkeypatch.setattr(
        pagefetch.trafilatura, "extract", lambda html, **kwargs: "正文内容"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><title>上海住宿攻略</title><body>正文</body></html>",
        )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    page = fetcher.fetch("https://example.com/a")
    assert page.text == "正文内容"
    assert page.title == "上海住宿攻略"
    assert page.url == "https://example.com/a"


def test_blocks_redirect_to_private_address():
    def resolver(host, port):
        address = "10.0.0.5" if host == "10.0.0.5" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "http://10.0.0.5/x"})

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=resolver
    )
    with pytest.raises(SourceError, match="private"):
        fetcher.fetch("https://example.com/a")
