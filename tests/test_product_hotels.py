import httpx
import pytest

from stay_agent.product.hotels import SerpApiGoogleHotels
from stay_agent.sources.base import SourceError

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


def _provider() -> SerpApiGoogleHotels:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["engine"] == "google_hotels"
        assert request.url.params["q"] == "上海 酒店"
        return httpx.Response(200, json=PAYLOAD)

    return SerpApiGoogleHotels("test-key", transport=httpx.MockTransport(handler))


def test_search_parses_offers():
    offers = _provider().search("上海", "2027-01-10", "2027-01-12")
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


def test_missing_key_raises():
    with pytest.raises(SourceError, match="SERPAPI_API_KEY"):
        SerpApiGoogleHotels("").search("上海", "2027-01-10", "2027-01-12")
