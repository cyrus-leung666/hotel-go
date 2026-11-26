import httpx

from stay_agent.product.context import CityEvents, CityTraffic, CityWeather

WEATHER = {
    "daily": {
        "time": ["2027-01-10", "2027-01-11"],
        "weather_code": [2, 2],
        "temperature_2m_max": [15.0, 16.0],
        "temperature_2m_min": [8.0, 9.0],
        "precipitation_sum": [0, 0.2],
    }
}


def test_city_weather_summary():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["latitude"] == "31.2304"
        return httpx.Response(200, json=WEATHER)

    weather = CityWeather(transport=httpx.MockTransport(handler))
    block = weather.fetch("上海", "2027-01-10", "2027-01-12")
    assert block["summary"] == "多云，8–16°C"
    assert block["source"] == "open-meteo"
    assert len(block["days"]) == 2


def test_city_traffic_summary_uses_default_origin():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["origin"] == "121.320000,31.194000"
        assert request.url.params["destination"] == "121.473700,31.230400"
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {
                    "paths": [
                        {"distance": "12000", "duration": "2100", "traffic_lights": 5}
                    ]
                },
            },
        )

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    block = traffic.route("上海")
    assert block["summary"] == "上海虹桥站→上海市中心 约 35 分钟"
    assert block["distance_km"] == 12.0


def test_city_events_filters_window():
    payload = {
        "events_results": [
            {
                "title": "展览A",
                "date": {"start_date": "Jan 11, 2027", "when": "Jan 11"},
                "venue": {"name": "上海展览中心"},
                "address": ["延安中路"],
                "link": "https://example.com/event-a",
            },
            {
                "title": "过期活动",
                "date": {"start_date": "Jan 1, 2027", "when": "Jan 1"},
                "venue": {"name": "某场馆"},
                "address": [],
                "link": "https://example.com/event-b",
            },
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["q"] == "Shanghai events"
        return httpx.Response(200, json=payload)

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    block = events.search("上海", "2027-01-10", "2027-01-12")
    assert block["count"] == 1
    assert block["events"][0]["title"] == "展览A"
    assert block["summary"] == "同期有 1 场活动"
