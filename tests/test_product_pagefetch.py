import socket
from datetime import datetime

import httpx
import pytest

from stay_agent.product import pagefetch
from stay_agent.product.cache import ProviderCache
from stay_agent.product.pagefetch import ArticleFetcher
from stay_agent.sources.base import SourceError

# Distinct value a re-stamping cache hit would emit; the first fetch runs
# before this is patched in, so a genuine cache hit must not contain it.
SENTINEL_FETCHED_AT = "2099-01-01T00:00:00+00:00"


def _public_resolver(host, port):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]


def _blocked_resolver(host, port):
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]


def _no_network_transport():
    def handler(request):
        pytest.fail("network call attempted")

    return httpx.MockTransport(handler)


def _html_response(text, title="标题"):
    return httpx.Response(
        200,
        headers={"content-type": "text/html; charset=utf-8"},
        text=f"<html><title>{title}</title><body>{text}</body></html>",
    )


class _FakeNetworkStream:
    def __init__(self, addr):
        self._addr = addr

    def get_extra_info(self, name):
        return self._addr if name == "server_addr" else None


def test_rejects_private_address():
    fetcher = ArticleFetcher(
        transport=_no_network_transport(), resolver=_blocked_resolver
    )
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

    def handler(request):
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
    assert page.final_url == "https://example.com/a"


def test_blocks_redirect_to_private_address():
    def resolver(host, port):
        address = "10.0.0.5" if host == "10.0.0.5" else "93.184.216.34"
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0))]

    def handler(request):
        return httpx.Response(302, headers={"location": "http://10.0.0.5/x"})

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=resolver
    )
    with pytest.raises(SourceError, match="private"):
        fetcher.fetch("https://example.com/a")


def test_transport_error_becomes_source_error():
    def handler(request):
        raise httpx.ConnectError("boom")

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    with pytest.raises(SourceError, match="page fetch failed"):
        fetcher.fetch("https://example.com/a")


def test_http_error_status():
    def handler(request):
        return httpx.Response(
            404,
            headers={"content-type": "text/html; charset=utf-8"},
            text="not found",
        )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    with pytest.raises(SourceError, match="404"):
        fetcher.fetch("https://example.com/a")


def test_too_many_redirects():
    def handler(request):
        return httpx.Response(302, headers={"location": "/next"})

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    with pytest.raises(SourceError, match="too many redirects"):
        fetcher.fetch("https://example.com/a")


def test_relative_redirect_preserves_requested_url(monkeypatch):
    monkeypatch.setattr(
        pagefetch.trafilatura, "extract", lambda html, **kwargs: "内容"
    )

    def handler(request):
        if request.url.path == "/a":
            return httpx.Response(302, headers={"location": "/b"})
        assert request.url.path == "/b"
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><title>重定向页</title><body>正文</body></html>",
        )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    page = fetcher.fetch("https://example.com/a")
    assert page.url == "https://example.com/a"
    assert page.final_url == "https://example.com/b"
    assert page.title == "重定向页"


def test_oversized_streamed_body_rejected():
    def handler(request):
        return httpx.Response(
            200,
            headers={"content-type": "text/html"},
            stream=httpx.ByteStream(b"x" * 2048),
        )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        max_bytes=1024,
    )
    with pytest.raises(SourceError, match="too large"):
        fetcher.fetch("https://example.com/a")


def test_declared_content_length_rejected():
    def handler(request):
        return httpx.Response(
            200,
            headers={
                "content-type": "text/html",
                "content-length": "10000000",
            },
            stream=httpx.ByteStream(b"ok"),
        )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    with pytest.raises(SourceError, match="too large"):
        fetcher.fetch("https://example.com/a")


def test_empty_extraction_rejected(monkeypatch):
    monkeypatch.setattr(
        pagefetch.trafilatura, "extract", lambda html, **kwargs: ""
    )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(lambda request: _html_response("正文")),
        resolver=_public_resolver,
    )
    with pytest.raises(SourceError, match="no article text"):
        fetcher.fetch("https://example.com/a")


def test_resolver_failure():
    def resolver(host, port):
        raise OSError("dns down")

    fetcher = ArticleFetcher(
        transport=_no_network_transport(), resolver=resolver
    )
    with pytest.raises(SourceError, match="cannot resolve host"):
        fetcher.fetch("https://example.com/a")


def test_mixed_public_and_private_resolver():
    def resolver(host, port):
        return [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0)),
        ]

    fetcher = ArticleFetcher(
        transport=_no_network_transport(), resolver=resolver
    )
    with pytest.raises(SourceError, match="private"):
        fetcher.fetch("https://example.com/a")


def test_redirect_to_forbidden_scheme():
    def handler(request):
        return httpx.Response(302, headers={"location": "file:///etc/passwd"})

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    with pytest.raises(SourceError, match="scheme"):
        fetcher.fetch("https://example.com/a")


def test_text_is_truncated_to_max_chars(monkeypatch):
    monkeypatch.setattr(
        pagefetch.trafilatura, "extract", lambda html, **kwargs: "字" * 7000
    )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(lambda request: _html_response("正文")),
        resolver=_public_resolver,
    )
    page = fetcher.fetch("https://example.com/a")
    assert len(page.text) == 6000


def test_fetched_at_is_populated_iso(monkeypatch):
    monkeypatch.setattr(
        pagefetch.trafilatura, "extract", lambda html, **kwargs: "正文"
    )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(lambda request: _html_response("正文")),
        resolver=_public_resolver,
    )
    page = fetcher.fetch("https://example.com/a")
    assert page.fetched_at
    datetime.fromisoformat(page.fetched_at)


def test_gbk_page_extracts_chinese_text():
    html = (
        '<html><head><meta charset="gb18030"><title>上海住宿攻略</title></head>'
        "<body><article><h1>上海住宿攻略</h1>"
        "<p>上海是一座非常适合旅游的城市，住宿选择很多。市中心有很多酒店，交通方便。</p>"
        "<p>建议提前预订酒店，尤其是在节假日和周末，价格会上涨，房间也比较紧张。</p>"
        "<p>如果预算有限，可以选择民宿或者青年旅舍，同样能够体验上海的生活。</p>"
        "</article></body></html>"
    )
    raw = html.encode("gb18030")

    def handler(request):
        return httpx.Response(
            200, headers={"content-type": "text/html"}, content=raw
        )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    page = fetcher.fetch("https://example.com/a")
    assert "上海" in page.text


def test_rejects_unsupported_content_type():
    def handler(request):
        return httpx.Response(
            200,
            headers={"content-type": "application/pdf"},
            content=b"%PDF-1.4",
        )

    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler), resolver=_public_resolver
    )
    with pytest.raises(SourceError, match="unsupported content type"):
        fetcher.fetch("https://example.com/a")


def test_ensure_public_peer_rejects_private():
    fetcher = ArticleFetcher(resolver=_public_resolver)
    response = httpx.Response(
        200,
        extensions={"network_stream": _FakeNetworkStream(("127.0.0.1", 80))},
    )
    with pytest.raises(SourceError, match="non-public peer"):
        fetcher._ensure_public_peer(response)


def test_ensure_public_peer_accepts_public():
    fetcher = ArticleFetcher(resolver=_public_resolver)
    response = httpx.Response(
        200,
        extensions={
            "network_stream": _FakeNetworkStream(("93.184.216.34", 443))
        },
    )
    fetcher._ensure_public_peer(response)


def test_ensure_public_peer_without_stream():
    fetcher = ArticleFetcher(resolver=_public_resolver)
    fetcher._ensure_public_peer(httpx.Response(200))


def test_article_cache_hit_skips_http(tmp_path, monkeypatch):
    calls: list[str] = []
    resolver_calls: list[str] = []

    def counting_resolver(host, port):
        resolver_calls.append(host)
        return _public_resolver(host, port)

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><head><title>攻略</title></head><body><article>" + "上海旅游" * 50 + "</article></body></html>",
        )

    cache = ProviderCache(tmp_path / "cache.db")
    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler),
        resolver=counting_resolver,
        cache=cache,
    )
    first = fetcher.fetch("https://example.com/a")
    original_fetched_at = first.fetched_at
    monkeypatch.setattr(pagefetch, "utc_now", lambda: SENTINEL_FETCHED_AT)
    second = fetcher.fetch("https://example.com/a")
    assert len(calls) == 1
    assert len(resolver_calls) == 1
    assert first.text == second.text
    assert second.fetched_at == first.fetched_at == original_fetched_at
    assert second.fetched_at != SENTINEL_FETCHED_AT


def test_article_cache_key_includes_url(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            text="<html><head><title>攻略</title></head><body><article>" + "上海旅游" * 50 + "</article></body></html>",
        )

    cache = ProviderCache(tmp_path / "cache.db")
    fetcher = ArticleFetcher(
        transport=httpx.MockTransport(handler),
        resolver=_public_resolver,
        cache=cache,
    )
    fetcher.fetch("https://example.com/a")
    fetcher.fetch("https://example.com/b")
    assert len(calls) == 2
