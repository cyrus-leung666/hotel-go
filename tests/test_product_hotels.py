"""Tests for the SerpApi Google Hotels price provider.

Real-sample note (recorded 2026-11-26 for 上海, 2027-01-10..2027-01-12):
city-level Google Hotels properties reliably include ``name``,
``property_token``, ``rate_per_night``, ``overall_rating``, ``reviews``,
``gps_coordinates`` and ``amenities``, but commonly omit ``neighborhood``,
``address`` and ``link``. Those map to empty strings, so ``area``/``address``
are not usable for distance ranking from this endpoint.
"""

import hashlib
import json
from pathlib import Path

import httpx
import pytest

from stay_agent.product.cache import ProviderCache
from stay_agent.product.hotels import SerpApiGoogleHotels
from stay_agent.product.quota import QuotaDecision, QuotaLedger
from stay_agent.sources.base import ConfigurationError, SnapshotStore, SourceError

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures"
REAL_SAMPLE = FIXTURE_DIR / "serpapi_google_hotels_sample.json"

PAYLOAD = {
    "properties": [
        {
            "name": "示例酒店A",
            "property_token": "h-a",
            "link": "https://example.com/a",
            "rate_per_night": {"extracted_lowest": "¥688"},
            "overall_rating": 4.7,
            "reviews": 2314,
            "address": "静安区南京西路 1 号",
            "neighborhood": "静安寺",
            "gps_coordinates": {"latitude": 31.22, "longitude": 121.45},
            "amenities": ["免费早餐", "免费 Wi-Fi"],
        },
        {
            "name": "无价格酒店",
            "property_token": "h-b",
            "rate_per_night": {},
        },
    ]
}

SEARCH_ARGS = ("上海", "2027-01-10", "2027-01-12")


def _provider() -> SerpApiGoogleHotels:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.scheme == "https"
        assert request.url.host == "serpapi.com"
        assert request.url.path == "/search.json"
        params = request.url.params
        assert params["engine"] == "google_hotels"
        assert params["q"] == "上海 酒店"
        assert params["check_in_date"] == "2027-01-10"
        assert params["check_out_date"] == "2027-01-12"
        assert params["currency"] == "CNY"
        assert params["gl"] == "cn"
        assert params["hl"] == "zh-cn"
        assert params["adults"] == "2"
        assert params["api_key"] == "test-key"
        return httpx.Response(200, json=PAYLOAD)

    return SerpApiGoogleHotels("test-key", transport=httpx.MockTransport(handler))


def _provider_for(payload: dict) -> SerpApiGoogleHotels:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    return SerpApiGoogleHotels("test-key", transport=httpx.MockTransport(handler))


def _provider_used(ledger: QuotaLedger, provider: str) -> int:
    return next(
        item["used"]
        for item in ledger.stats()["providers"]
        if item["provider"] == provider
    )


def test_search_parses_offers():
    offers = _provider().search(*SEARCH_ARGS)
    assert len(offers) == 1
    offer = offers[0]
    assert offer.hotel_id == "h-a"
    assert offer.name == "示例酒店A"
    assert offer.price_cny == 688.0
    assert offer.area == "静安寺"
    assert offer.rating == 4.7
    assert offer.review_count == 2314
    assert offer.breakfast is True
    assert offer.lat == 31.22
    assert offer.source == "serpapi-google-hotels"


def test_search_sorts_cheapest_first_and_respects_limit():
    payload = {
        "properties": [
            {
                "name": "贵酒店",
                "property_token": "h-900",
                "rate_per_night": {"extracted_lowest": "¥900"},
            },
            {
                "name": "便宜酒店",
                "property_token": "h-500",
                "rate_per_night": {"extracted_lowest": "¥500"},
            },
            {
                "name": "中间酒店",
                "property_token": "h-700",
                "rate_per_night": {"lowest": 700},
            },
        ]
    }

    offers = _provider_for(payload).search(*SEARCH_ARGS, limit=2)

    assert [offer.hotel_id for offer in offers] == ["h-500", "h-700"]
    assert [offer.price_cny for offer in offers] == [500.0, 700.0]


def test_properties_not_list_raises():
    with pytest.raises(
        SourceError, match="unexpected serpapi google_hotels response"
    ):
        _provider_for({"properties": {"name": "坏结构"}}).search(*SEARCH_ARGS)


def test_non_dict_properties_are_skipped():
    payload = {
        "properties": [
            1,
            {
                "name": "正常酒店",
                "property_token": "h-ok",
                "rate_per_night": {"extracted_lowest": "¥100"},
            },
        ]
    }

    offers = _provider_for(payload).search(*SEARCH_ARGS)

    assert [offer.hotel_id for offer in offers] == ["h-ok"]


def test_bad_field_types_are_tolerated():
    payload = {
        "properties": [
            {
                "name": "容错酒店",
                "property_token": "h-t",
                "rate_per_night": {"extracted_lowest": "¥300"},
                "gps_coordinates": [31.2, 121.4],
                "amenities": 5,
            }
        ]
    }

    offer = _provider_for(payload).search(*SEARCH_ARGS)[0]

    assert offer.area == ""
    assert offer.lat is None
    assert offer.lon is None
    assert offer.breakfast is None


def test_string_rate_per_night_is_skipped():
    payload = {
        "properties": [
            {
                "name": "坏价格酒店",
                "property_token": "h-x",
                "rate_per_night": "¥688",
            }
        ]
    }

    assert _provider_for(payload).search(*SEARCH_ARGS) == []


def test_negative_rating_and_reviews_are_clamped():
    payload = {
        "properties": [
            {
                "name": "负分酒店",
                "property_token": "h-n",
                "rate_per_night": {"extracted_lowest": "¥200"},
                "overall_rating": -1.5,
                "reviews": -20,
            }
        ]
    }

    offer = _provider_for(payload).search(*SEARCH_ARGS)[0]

    assert offer.rating == 0.0
    assert offer.review_count == 0


def test_neighborhood_list_is_joined():
    payload = {
        "properties": [
            {
                "name": "列表区域酒店",
                "property_token": "h-nb",
                "rate_per_night": {"extracted_lowest": "¥250"},
                "neighborhood": ["静安寺", "南京西路"],
            }
        ]
    }

    offer = _provider_for(payload).search(*SEARCH_ARGS)[0]

    assert offer.area == "静安寺、南京西路"


def test_missing_property_token_uses_stable_hash():
    payload = {
        "properties": [
            {
                "name": "无Token酒店",
                "link": "https://example.com/x",
                "rate_per_night": {"extracted_lowest": "¥100"},
            }
        ]
    }

    offer = _provider_for(payload).search(*SEARCH_ARGS)[0]
    digest = hashlib.sha1(
        "无Token酒店|https://example.com/x".encode("utf-8")
    ).hexdigest()[:12]

    assert offer.hotel_id == f"hotel-{digest}"


def test_item_without_name_or_link_is_skipped():
    payload = {
        "properties": [{"rate_per_night": {"extracted_lowest": "¥100"}}]
    }

    assert _provider_for(payload).search(*SEARCH_ARGS) == []


def test_no_results_error_returns_empty():
    payload = {"error": "Google Hotels hasn't returned any results for this query."}

    assert _provider_for(payload).search(*SEARCH_ARGS) == []


def test_other_error_raises():
    with pytest.raises(SourceError, match="quota exceeded"):
        _provider_for({"error": "quota exceeded"}).search(*SEARCH_ARGS)


def test_missing_key_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        pytest.fail("network call attempted")

    transport = httpx.MockTransport(handler)
    with pytest.raises(ConfigurationError, match="SERPAPI_API_KEY"):
        SerpApiGoogleHotels("", transport=transport).search(*SEARCH_ARGS)


def test_missing_key_refunds_reserved_quota(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
    search = SerpApiGoogleHotels("", cache=cache, quota=ledger)

    with pytest.raises(ConfigurationError, match="SERPAPI_API_KEY"):
        search.search(*SEARCH_ARGS)

    assert _provider_used(ledger, "serpapi") == 0


def test_snapshot_round_trip(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=PAYLOAD)

    store = SnapshotStore(tmp_path, "demo", record=True)
    recorded = SerpApiGoogleHotels(
        "test-key", store=store, transport=httpx.MockTransport(handler)
    ).search(*SEARCH_ARGS)
    replay_store = SnapshotStore(tmp_path, "demo")
    replayed = SerpApiGoogleHotels("", store=replay_store).search(*SEARCH_ARGS)

    assert [
        offer.model_dump(exclude={"fetched_at"}) for offer in replayed
    ] == [
        offer.model_dump(exclude={"fetched_at"}) for offer in recorded
    ]


@pytest.mark.skipif(not REAL_SAMPLE.exists(), reason="real SerpApi sample not recorded")
def test_real_serpapi_sample_parses():
    payload = json.loads(REAL_SAMPLE.read_text(encoding="utf-8"))

    offers = _provider_for(payload).search(*SEARCH_ARGS)

    assert offers
    assert all(offer.price_cny > 0 for offer in offers)
    assert all(offer.source == "serpapi-google-hotels" for offer in offers)
    # City-level results commonly omit neighborhood/address/link.
    assert all(offer.area == "" and offer.address == "" for offer in offers)
    assert all(offer.breakfast is True for offer in offers)


def test_hotels_cache_hit_skips_http_and_marks_cached(tmp_path, monkeypatch):
    times = iter(
        ["2026-12-01T00:00:00+00:00", "2026-12-02T00:00:00+00:00"]
    )
    monkeypatch.setattr(
        "stay_agent.product.hotels.utc_now", lambda: next(times)
    )
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "properties": [
                    {
                        "name": "测试酒店",
                        "rate_per_night": {"extracted_lowest": 688},
                        "property_token": "tok-1",
                        "overall_rating": 4.6,
                        "reviews": 100,
                    }
                ]
            },
        )

    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
    search = SerpApiGoogleHotels(
        "key",
        transport=httpx.MockTransport(handler),
        cache=cache,
        quota=ledger,
    )

    first = search.search("上海", "2026-12-05", "2026-12-07")
    second = search.search("上海", "2026-12-05", "2026-12-07")

    assert len(calls) == 1
    assert first[0].price_status == "live"
    assert second[0].price_status == "cached"
    assert first[0].fetched_at == "2026-12-01T00:00:00+00:00"
    assert second[0].fetched_at == first[0].fetched_at
    assert _provider_used(ledger, "serpapi") == 1


def test_hotels_cache_key_includes_dates(tmp_path):
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        return httpx.Response(200, json={"properties": []})

    cache = ProviderCache(tmp_path / "cache.db")
    search = SerpApiGoogleHotels(
        "key", transport=httpx.MockTransport(handler), cache=cache
    )
    search.search("上海", "2026-12-05", "2026-12-07")
    search.search("上海", "2026-12-06", "2026-12-08")
    assert len(calls) == 2


def test_missing_key_refunds_bypass_mode(tmp_path):
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
    search = SerpApiGoogleHotels("", cache=None, quota=ledger)

    with pytest.raises(ConfigurationError, match="SERPAPI_API_KEY"):
        search.search(*SEARCH_ARGS)

    assert _provider_used(ledger, "serpapi") == 0


def test_missing_key_refunds_record_mode(tmp_path):
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
    store = SnapshotStore(tmp_path, "demo", record=True)
    search = SerpApiGoogleHotels("", store=store, quota=ledger)

    with pytest.raises(ConfigurationError, match="SERPAPI_API_KEY"):
        search.search(*SEARCH_ARGS)

    assert _provider_used(ledger, "serpapi") == 0


def test_configuration_error_refunds_only_its_own_unit(tmp_path):
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
    assert ledger.reserve("serpapi") == QuotaDecision.ALLOW
    search = SerpApiGoogleHotels(
        "", cache=ProviderCache(tmp_path / "cache.db"), quota=ledger
    )

    with pytest.raises(ConfigurationError, match="SERPAPI_API_KEY"):
        search.search(*SEARCH_ARGS)

    assert _provider_used(ledger, "serpapi") == 1


def test_provider_error_fallback_keeps_reserved_unit(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})

    def ok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=PAYLOAD)

    first = SerpApiGoogleHotels(
        "key",
        transport=httpx.MockTransport(ok_handler),
        cache=cache,
        quota=ledger,
    )
    assert first.search(*SEARCH_ARGS)[0].price_status == "live"
    with cache._connect() as conn:
        conn.execute(
            "UPDATE cache_entries SET expires_at='2000-01-01T00:00:00+00:00'"
        )

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    second = SerpApiGoogleHotels(
        "key",
        transport=httpx.MockTransport(failing_handler),
        cache=cache,
        quota=ledger,
    )
    offers = second.search(*SEARCH_ARGS)

    assert offers[0].price_status == "stale"
    assert _provider_used(ledger, "serpapi") == 2
