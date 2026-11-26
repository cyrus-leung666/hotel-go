import httpx
import pytest

from stay_agent.product.websearch import BochaSearch
from stay_agent.sources.base import SourceError

PAYLOAD = {
    "code": 200,
    "log_id": "log-1",
    "data": {
        "webPages": {
            "value": [
                {
                    "name": "上海酒店怎么选",
                    "url": "https://example.com/a",
                    "snippet": "避开外滩高价",
                    "summary": "长摘要",
                    "siteName": "example",
                    "datePublished": "2026-11-01",
                }
            ]
        }
    },
}


def test_bocha_parses_results():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(200, json=PAYLOAD)

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    results = search.search("上海 酒店 怎么选", count=3)

    assert len(results) == 1
    assert results[0].title == "上海酒店怎么选"
    assert results[0].url == "https://example.com/a"
    assert results[0].id.startswith("web-")
    assert results[0].query == "上海 酒店 怎么选"


def test_bocha_error_code_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"code": 403, "msg": "insufficient balance"})

    search = BochaSearch("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="403"):
        search.search("上海 酒店")


def test_bocha_missing_key_raises():
    with pytest.raises(SourceError, match="BOCHA_API_KEY"):
        BochaSearch("").search("上海 酒店")
