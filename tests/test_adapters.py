from __future__ import annotations

import httpx
import pytest

from stay_agent.config import Settings
from stay_agent.sources import (
    AmapTraffic,
    OpenMeteoWeather,
    SerpApiEvents,
    SerpApiHotels,
    SnapshotStore,
    SourceError,
    build_sources,
)


def test_open_meteo_parses_daily_forecast():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/forecast"
        return httpx.Response(200, json={
            "daily": {
                "time": ["2026-12-20", "2026-12-21"],
                "weather_code": [2, 61],
                "temperature_2m_max": [21.0, 18.0],
                "temperature_2m_min": [14.0, 13.0],
                "precipitation_sum": [0.0, 3.2],
            }
        })

    source = OpenMeteoWeather(transport=httpx.MockTransport(handler))
    result = source.forecast("南山区", "2026-12-20", "2026-12-22")

    assert result["source"] == "open-meteo"
    assert [day["date"] for day in result["days"]] == ["2026-12-20", "2026-12-21"]
    assert result["days"][0]["condition"] == "多云"
    assert result["days"][1]["condition"] == "小雨"
    assert result["days"][1]["precip_mm"] == 3.2


def test_open_meteo_snapshot_round_trip(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "daily": {
                "time": ["2026-12-20"],
                "weather_code": [0],
                "temperature_2m_max": [22.0],
                "temperature_2m_min": [15.0],
                "precipitation_sum": [0.0],
            }
        })

    record = SnapshotStore(tmp_path, "demo", record=True)
    live = OpenMeteoWeather(store=record, transport=httpx.MockTransport(handler))
    first = live.forecast("南山区", "2026-12-20", "2026-12-21")

    replay = OpenMeteoWeather(store=SnapshotStore(tmp_path, "demo"))
    second = replay.forecast("南山区", "2026-12-20", "2026-12-21")

    assert first == second
    assert first["days"][0]["condition"] == "晴"


def test_open_meteo_rejects_unknown_district():
    source = OpenMeteoWeather()

    with pytest.raises(SourceError, match="unsupported district"):
        source.forecast("盐田", "2026-12-20", "2026-12-21")


def test_amap_parses_driving_route():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/geocode/geo"):
            return httpx.Response(200, json={
                "status": "1",
                "geocodes": [{"location": "113.930000,22.533300"}],
            })
        return httpx.Response(200, json={
            "status": "1",
            "route": {"paths": [{"distance": "8400", "duration": "900", "traffic_lights": "8"}]},
        })

    source = AmapTraffic("test-key", transport=httpx.MockTransport(handler))
    result = source.route("南山区", "深圳湾口岸", "南山科技园", "2026-12-20T09:00:00+08:00")

    assert result["source"] == "amap"
    assert result["routes"][0]["distance_km"] == 8.4
    assert result["routes"][0]["duration_min"] == 15.0
    assert result["routes"][0]["congestion"] == "light"
    assert result["routes"][0]["traffic_lights"] == 8


def test_amap_requires_key():
    source = AmapTraffic("")

    with pytest.raises(SourceError, match="AMAP_API_KEY"):
        source.route("南山区")


def test_serpapi_events_parses_and_filters_window():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "events_results": [
                {
                    "title": "深圳湾国际艺术展",
                    "date": {"start_date": "Dec 20", "when": "Sat, Dec 20"},
                    "address": ["深圳湾艺术中心"],
                    "link": "https://example.test/event",
                    "venue": {"name": "深圳湾艺术中心"},
                    "description": "艺术展",
                },
                {
                    "title": "已经结束的活动",
                    "date": {"start_date": "Dec 1", "when": "Mon, Dec 1"},
                    "address": ["旧场馆"],
                    "venue": {"name": "旧场馆"},
                },
            ]
        })

    source = SerpApiEvents("test-key", transport=httpx.MockTransport(handler))
    result = source.search("南山区", "2026-12-20", "2026-12-23", "展览")

    assert result["source"] == "serpapi-google-events"
    assert result["count"] == 1
    assert result["events"][0]["title"] == "深圳湾国际艺术展"
    assert result["events"][0]["start"] == "2026-12-20"


def test_serpapi_events_surfaces_api_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"error": "Invalid API key"})

    source = SerpApiEvents("bad-key", transport=httpx.MockTransport(handler))

    with pytest.raises(SourceError, match="Invalid API key"):
        source.search("南山区", "2026-12-20", "2026-12-23")


def test_serpapi_events_uses_english_city_query():
    queries: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        queries.append(request.url.params.get("q", ""))
        return httpx.Response(200, json={"events_results": []})

    source = SerpApiEvents("test-key", transport=httpx.MockTransport(handler))
    source.search("南山区", "2026-11-27", "2026-11-30", "展览")
    source.search("南山区", "2026-11-27", "2026-11-30")

    assert queries == ["Shenzhen exhibitions", "Shenzhen events"]


def test_serpapi_events_treats_no_results_as_empty():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "error": "Google hasn't returned any results for this query."
        })

    source = SerpApiEvents("test-key", transport=httpx.MockTransport(handler))
    result = source.search("南山区", "2026-11-27", "2026-11-30")

    assert result["count"] == 0
    assert result["events"] == []
    assert result["scope"] == "city"


def test_serpapi_events_labels_city_scope_and_detected_district():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "events_results": [
                {
                    "title": "深圳湾国际艺术展",
                    "date": {"start_date": "Nov 27", "when": "Nov 27"},
                    "address": ["深圳湾艺术中心", "南山区, 深圳"],
                    "venue": {"name": "深圳湾艺术中心"},
                },
                {
                    "title": "Shenzhen Symphony",
                    "date": {"start_date": "Nov 27", "when": "Nov 27, 8:00 PM"},
                    "address": ["Shenzhen Concert Hall", "Shenzhen, China"],
                    "venue": {"name": "Shenzhen Concert Hall"},
                },
            ]
        })

    source = SerpApiEvents("test-key", transport=httpx.MockTransport(handler))
    result = source.search("南山区", "2026-11-27", "2026-11-30")

    assert result["scope"] == "city"
    assert [event["district"] for event in result["events"]] == ["南山区", "深圳市"]


def test_serpapi_hotels_parses_filters_and_sorts():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "properties": [
                {
                    "property_token": "tok-hi",
                    "name": "深圳南山希尔顿",
                    "overall_rating": 4.6,
                    "hotel_class": "5-star hotel",
                    "rate_per_night": {"lowest": "¥688", "extracted_lowest": 688},
                    "link": "https://example.test/hi",
                },
                {
                    "property_token": "tok-lo",
                    "name": "深圳南山快捷",
                    "overall_rating": 4.1,
                    "hotel_class": "3-star hotel",
                    "rate_per_night": {"lowest": "¥288", "extracted_lowest": 288},
                    "link": "https://example.test/lo",
                },
            ]
        })

    source = SerpApiHotels("test-key", transport=httpx.MockTransport(handler))
    result = source.search(
        "南山区", "2026-12-20", "2026-12-22", max_price=500, min_rating=4.0
    )

    assert result["count"] == 1
    assert result["offers"][0]["id"] == "tok-lo"
    assert result["offers"][0]["price"] == 288.0
    assert result["offers"][0]["rating"] == 4.1


def test_serpapi_hotels_find_matches_name():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={
            "properties": [
                {"property_token": "tok-1", "name": "深圳湾景酒店", "link": "l1"},
                {"property_token": "tok-2", "name": "其他酒店", "link": "l2"},
            ]
        })

    source = SerpApiHotels("test-key", transport=httpx.MockTransport(handler))
    result = source.find("湾景")

    assert result["count"] == 1
    assert result["hotels"][0]["id"] == "tok-1"


def test_build_sources_modes(tmp_path):
    synthetic = build_sources(Settings(data_source="synthetic"))
    assert synthetic.mode == "synthetic"
    assert synthetic.weather is None

    with pytest.raises(SourceError, match="requires STAY_SNAPSHOT_ID"):
        build_sources(Settings(data_source="replay"))

    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "index.jsonl").write_text("", encoding="utf-8")
    replay = build_sources(Settings(
        data_source="replay",
        snapshot_id="demo",
        snapshot_dir=tmp_path,
    ))
    assert replay.mode == "replay"
    assert replay.weather is not None
    assert replay.hotels is not None

    live = build_sources(Settings(data_source="live"))
    assert live.mode == "live"
    assert live.traffic is not None

    with pytest.raises(SourceError, match="--record requires"):
        build_sources(Settings(data_source="live", record_snapshot=True))
