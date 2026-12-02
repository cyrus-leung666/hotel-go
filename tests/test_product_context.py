import httpx
import pytest

from stay_agent.product.cache import CacheKey, ProviderCache
from stay_agent.product.context import CityEvents, CityTraffic, CityWeather
from stay_agent.product.quota import QuotaExhausted, QuotaLedger
from stay_agent.sources.base import ConfigurationError, SourceError

WEATHER = {
    "daily": {
        "time": ["2027-01-10", "2027-01-11"],
        "weather_code": [2, 2],
        "temperature_2m_max": [15.0, 16.0],
        "temperature_2m_min": [8.0, 9.0],
        "precipitation_sum": [0, 0.2],
    }
}

# Distinct value a re-stamping cache hit would emit; the first fetch runs
# before this is patched in, so a genuine cache hit must not contain it.
SENTINEL_FETCHED_AT = "2099-01-01T00:00:00+00:00"


def _provider_used(ledger: QuotaLedger, provider: str) -> int:
    return next(
        item["used"]
        for item in ledger.stats()["providers"]
        if item["provider"] == provider
    )


def test_city_weather_summary():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["latitude"] == "31.2304"
        assert request.url.params["longitude"] == "121.4737"
        assert request.url.params["timezone"] == "Asia/Shanghai"
        assert request.url.params["start_date"] == "2027-01-10"
        assert request.url.params["end_date"] == "2027-01-11"
        return httpx.Response(200, json=WEATHER)

    weather = CityWeather(transport=httpx.MockTransport(handler))
    block = weather.fetch("上海", "2027-01-10", "2027-01-12")
    assert block["summary"] == "多云，8–16°C"
    assert block["source"] == "open-meteo"
    assert len(block["days"]) == 2
    assert block["days"][0]["precip_mm"] == 0
    assert block["days"][1]["precip_mm"] == 0.2


def test_city_weather_requires_checkout_after_checkin():
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("open-meteo must not be called")

    weather = CityWeather(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="checkout must be after checkin"):
        weather.fetch("上海", "2027-01-12", "2027-01-12")


def test_city_weather_rejects_non_object_daily():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"daily": ["not", "an", "object"]})

    weather = CityWeather(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="unexpected open-meteo"):
        weather.fetch("上海", "2027-01-10", "2027-01-12")


def test_city_weather_rejects_non_list_time():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"daily": {"time": "2027-01-10"}})

    weather = CityWeather(transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="unexpected open-meteo"):
        weather.fetch("上海", "2027-01-10", "2027-01-12")


def test_city_weather_tolerates_non_numeric_values():
    payload = {
        "daily": {
            "time": ["2027-01-10", 123],
            "weather_code": ["2"],
            "temperature_2m_max": ["n/a"],
            "temperature_2m_min": [None],
            "precipitation_sum": ["trace"],
        }
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    weather = CityWeather(transport=httpx.MockTransport(handler))
    block = weather.fetch("上海", "2027-01-10", "2027-01-12")
    assert len(block["days"]) == 1
    day = block["days"][0]
    assert day["date"] == "2027-01-10"
    assert day["weather_code"] == 2
    assert day["condition"] == "多云"
    assert day["temp_max_c"] is None
    assert day["temp_min_c"] is None
    assert day["precip_mm"] is None
    assert block["summary"] == "多云"


def test_city_traffic_summary_uses_default_origin():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["origin"] == "121.320000,31.194000"
        assert request.url.params["destination"] == "121.473700,31.230400"
        assert request.url.params["extensions"] == "all"
        assert request.url.params["strategy"] == "0"
        assert request.url.params["key"] == "test-key"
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
    assert block["duration_min"] == 35.0
    assert block["traffic_lights"] == 5


def test_city_traffic_geocodes_custom_points():
    calls: list[str] = []
    locations = {"外滩": "121.490000,31.240000", "静安寺": "121.445000,31.223000"}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/v3/geocode/geo":
            address = request.url.params["address"]
            assert request.url.params["city"] == "上海"
            return httpx.Response(
                200,
                json={"status": "1", "geocodes": [{"location": locations[address]}]},
            )
        assert request.url.params["origin"] == locations["外滩"]
        assert request.url.params["destination"] == locations["静安寺"]
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {
                    "paths": [
                        {"distance": "5400", "duration": "1200", "traffic_lights": 2}
                    ]
                },
            },
        )

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    block = traffic.route("上海", origin="外滩", destination="静安寺")
    assert calls == ["/v3/geocode/geo", "/v3/geocode/geo", "/v3/direction/driving"]
    assert block["summary"] == "外滩→静安寺 约 20 分钟"
    assert block["duration_min"] == 20.0


def test_city_traffic_requires_api_key():
    traffic = CityTraffic("")
    with pytest.raises(SourceError, match="AMAP_API_KEY"):
        traffic.route("上海")


def test_city_traffic_rejects_amap_error_status():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "0", "info": "INVALID_USER_KEY"})

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="amap error"):
        traffic.route("上海")


def test_city_traffic_rejects_empty_paths():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "1", "route": {"paths": []}})

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="no driving route"):
        traffic.route("上海")


def test_city_traffic_rejects_malformed_route():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "1", "route": []})

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="unexpected amap response"):
        traffic.route("上海")


def test_city_traffic_rejects_invalid_distance():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {"paths": [{"distance": "n/a", "duration": "600"}]},
            },
        )

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="invalid route"):
        traffic.route("上海")


def test_city_traffic_skips_non_dict_paths():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {
                    "paths": [
                        "junk",
                        {"distance": "6000", "duration": "900", "traffic_lights": "3"},
                    ]
                },
            },
        )

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    block = traffic.route("上海")
    assert block["distance_km"] == 6.0
    assert block["duration_min"] == 15.0
    assert block["traffic_lights"] == 3


def test_city_traffic_rejects_bad_geocode_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "1", "geocodes": [{"location": ""}]})

    traffic = CityTraffic("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="could not geocode"):
        traffic.route("上海", origin="外滩")


def test_city_events_filters_window():
    payload = {
        "events_results": [
            {
                "title": "展览A",
                "date": {"start_date": "Jan 11, 2027", "when": "Jan 11"},
                "venue": {"name": "上海展览中心"},
                "address": ["延安中路"],
                "link": "https://example.com/event-a",
                "description": "现代艺术展",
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
        assert request.url.params["location"] == "Shanghai, China"
        assert request.url.params["gl"] == "cn"
        assert request.url.params["hl"] == "zh-cn"
        assert request.url.params["engine"] == "google_events"
        return httpx.Response(200, json=payload)

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    block = events.search("上海", "2027-01-10", "2027-01-12")
    assert block["count"] == 1
    assert block["events"][0]["title"] == "展览A"
    assert block["events"][0]["description"] == "现代艺术展"
    assert block["summary"] == "同期有 1 场活动"


def test_city_events_ids_are_stable_unique_and_skip_titleless():
    payload = {
        "events_results": [
            {
                "title": "展览A",
                "date": {"start_date": "Jan 11, 2027", "when": "Jan 11"},
                "venue": {"name": "上海展览中心"},
                "address": [],
                "link": "https://example.com/a",
            },
            {
                "title": "展览A",
                "date": {"start_date": "Jan 11, 2027", "when": "Jan 11"},
                "venue": {"name": "西岸美术馆"},
                "address": [],
                "link": "https://example.com/b",
            },
            {
                "title": "",
                "date": {"start_date": "Jan 11, 2027"},
                "venue": {"name": "某场馆"},
                "address": [],
                "link": "https://example.com/c",
            },
            "not-an-event",
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    first = events.search("上海", "2027-01-10", "2027-01-12")
    second = events.search("上海", "2027-01-10", "2027-01-12")
    assert first["count"] == 2
    ids = [event["id"] for event in first["events"]]
    assert len(set(ids)) == 2
    assert ids == [event["id"] for event in second["events"]]
    assert all(event_id.startswith("evt-") for event_id in ids)


def test_city_events_dedupes_identical_events():
    item = {
        "title": "展览A",
        "date": {"start_date": "Jan 11, 2027", "when": "Jan 11"},
        "venue": {"name": "上海展览中心"},
        "address": [],
        "link": "https://example.com/a",
    }
    payload = {"events_results": [item, dict(item)]}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    block = events.search("上海", "2027-01-10", "2027-01-12")
    assert block["count"] == 1


def test_city_events_yearless_dates_roll_into_window():
    payload = {
        "events_results": [
            {
                "title": "跨年活动",
                "date": {"start_date": "Jan 1"},
                "venue": {"name": "场馆"},
                "address": [],
                "link": "https://example.com/ny",
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    block = events.search("上海", "2026-12-30", "2027-01-02")
    assert block["count"] == 1
    event = block["events"][0]
    assert event["start"] == "2027-01-01"
    assert event["date_text"] == "2027-01-01"


def test_city_events_falls_back_to_address_for_venue():
    payload = {
        "events_results": [
            {
                "title": "市集",
                "date": {"start_date": "Jan 11, 2027", "when": "Jan 11"},
                "address": ["延安中路"],
                "link": "https://example.com/market",
            }
        ]
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=payload)

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    block = events.search("上海", "2027-01-10", "2027-01-12")
    assert block["events"][0]["venue"] == "延安中路"


def test_city_events_no_results_returns_empty_block():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"error": "Google hasn't returned any results for this query."}
        )

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    block = events.search("上海", "2027-01-10", "2027-01-12")
    assert block["count"] == 0
    assert block["events"] == []
    assert block["summary"] == "暂无活动数据"


def test_city_events_rejects_non_list_results():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"events_results": "nope"})

    events = CityEvents("test-key", transport=httpx.MockTransport(handler))
    with pytest.raises(SourceError, match="unexpected serpapi"):
        events.search("上海", "2027-01-10", "2027-01-12")


def test_weather_cache_hit_skips_http(tmp_path, monkeypatch):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "daily": {
                    "time": ["2026-12-05"],
                    "weather_code": [1],
                    "temperature_2m_max": [20],
                    "temperature_2m_min": [12],
                    "precipitation_sum": [0],
                }
            },
        )

    cache = ProviderCache(tmp_path / "cache.db")
    weather = CityWeather(transport=httpx.MockTransport(handler), cache=cache)
    first = weather.fetch("上海", "2026-12-05", "2026-12-07")
    original_fetched_at = first["fetched_at"]
    monkeypatch.setattr(
        "stay_agent.product.context.utc_now", lambda: SENTINEL_FETCHED_AT
    )
    second = weather.fetch("上海", "2026-12-05", "2026-12-07")
    assert len(calls) == 1
    assert second == first
    assert second["summary"] == first["summary"]
    assert second["fetched_at"] == first["fetched_at"] == original_fetched_at
    assert second["fetched_at"] != SENTINEL_FETCHED_AT


def test_traffic_cache_hit_skips_http(tmp_path, monkeypatch):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {
                    "paths": [
                        {"distance": "1000", "duration": "600", "traffic_lights": "1"}
                    ]
                },
            },
        )

    cache = ProviderCache(tmp_path / "cache.db")
    traffic = CityTraffic("key", transport=httpx.MockTransport(handler), cache=cache)
    first = traffic.route("上海")
    original_fetched_at = first["fetched_at"]
    monkeypatch.setattr(
        "stay_agent.product.context.utc_now", lambda: SENTINEL_FETCHED_AT
    )
    second = traffic.route("上海")
    assert len(calls) == 1
    assert second == first
    assert second["summary"] == first["summary"]
    assert second["fetched_at"] == first["fetched_at"] == original_fetched_at
    assert second["fetched_at"] != SENTINEL_FETCHED_AT


def test_events_cache_hit_uses_one_quota_unit(tmp_path, monkeypatch):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "events_results": [
                    {
                        "title": "冬季节",
                        "date": {"start_date": "2026-12-05", "when": "Dec 5"},
                        "venue": {"name": "上海展览中心"},
                        "link": "https://example.com/winter-fest",
                        "description": "冬季市集",
                    }
                ]
            },
        )

    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
    events = CityEvents(
        "key",
        transport=httpx.MockTransport(handler),
        cache=cache,
        quota=ledger,
    )
    first = events.search("上海", "2026-12-05", "2026-12-07")
    original_fetched_at = first["fetched_at"]
    monkeypatch.setattr(
        "stay_agent.product.context.utc_now", lambda: SENTINEL_FETCHED_AT
    )
    second = events.search("上海", "2026-12-05", "2026-12-07")
    assert len(calls) == 1
    assert _provider_used(ledger, "serpapi") == 1
    assert second == first
    assert second["count"] == first["count"] == 1
    assert second["events"] == first["events"]
    assert second["events"]
    assert second["fetched_at"] == first["fetched_at"] == original_fetched_at
    assert second["fetched_at"] != SENTINEL_FETCHED_AT


def test_events_quota_exhausted_cold_cache_raises(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"events_results": []})

    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 1})
    ledger.reserve("serpapi")
    events = CityEvents(
        "key",
        transport=httpx.MockTransport(handler),
        cache=cache,
        quota=ledger,
    )
    with pytest.raises(QuotaExhausted) as excinfo:
        events.search("上海", "2026-12-05", "2026-12-07")
    assert excinfo.value.retryable is False
    assert excinfo.value.next_action == "本月额度已用完，可稍后重试或切换演示模式"
    assert calls == []


def test_events_fresh_cache_hit_skips_quota_reserve(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"events_results": []})

    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 1})
    events = CityEvents(
        "key",
        transport=httpx.MockTransport(handler),
        cache=cache,
        quota=ledger,
    )
    first = events.search("上海", "2026-12-05", "2026-12-07")
    assert cache.stats()["fresh"] == 1
    second = events.search("上海", "2026-12-05", "2026-12-07")
    assert second == first
    assert len(calls) == 1
    assert _provider_used(ledger, "serpapi") == 1


def test_events_stale_cache_served_when_quota_exhausted(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"events_results": []})

    payload = {
        "city": "上海",
        "summary": "暂无活动数据",
        "count": 0,
        "events": [],
        "source": "serpapi-google-events",
        "fetched_at": "2026-11-30T00:00:00+00:00",
    }
    cache = ProviderCache(tmp_path / "cache.db")
    key = CacheKey.build(
        "serpapi-google-events",
        "search",
        {"city": "上海", "start": "2026-12-05", "end": "2026-12-07"},
        version=CityEvents.cache_version,
    )
    cache.put(key, payload, ttl_s=0, stale_ttl_s=3600)
    hit = cache.get(key)
    assert hit is not None and hit.stale
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 1})
    ledger.reserve("serpapi")
    events = CityEvents(
        "key",
        transport=httpx.MockTransport(handler),
        cache=cache,
        quota=ledger,
    )
    block = events.search("上海", "2026-12-05", "2026-12-07")
    assert block == payload
    assert calls == []
    assert _provider_used(ledger, "serpapi") == 1


def test_weather_cache_key_includes_dates(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "daily": {
                    "time": ["2026-12-05"],
                    "weather_code": [1],
                    "temperature_2m_max": [20],
                    "temperature_2m_min": [12],
                    "precipitation_sum": [0],
                }
            },
        )

    cache = ProviderCache(tmp_path / "cache.db")
    weather = CityWeather(transport=httpx.MockTransport(handler), cache=cache)
    weather.fetch("上海", "2026-12-05", "2026-12-07")
    weather.fetch("上海", "2026-12-06", "2026-12-08")
    assert len(calls) == 2


def test_traffic_cache_key_includes_city(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(
            200,
            json={
                "status": "1",
                "route": {
                    "paths": [
                        {"distance": "1000", "duration": "600", "traffic_lights": "1"}
                    ]
                },
            },
        )

    cache = ProviderCache(tmp_path / "cache.db")
    traffic = CityTraffic("key", transport=httpx.MockTransport(handler), cache=cache)
    traffic.route("上海")
    traffic.route("广州")
    assert len(calls) == 2


def test_events_cache_key_includes_dates(tmp_path):
    calls: list[str] = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"events_results": []})

    cache = ProviderCache(tmp_path / "cache.db")
    events = CityEvents("key", transport=httpx.MockTransport(handler), cache=cache)
    events.search("上海", "2026-12-05", "2026-12-07")
    events.search("上海", "2026-12-06", "2026-12-08")
    assert len(calls) == 2


def test_traffic_missing_key_raises_configuration_error(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"amap": 10})
    traffic = CityTraffic("", cache=cache, quota=ledger)

    with pytest.raises(ConfigurationError, match="AMAP_API_KEY"):
        traffic.route("上海")


def test_events_missing_key_refunds_reserved_quota(tmp_path):
    cache = ProviderCache(tmp_path / "cache.db")
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 10})
    events = CityEvents("", cache=cache, quota=ledger)

    with pytest.raises(ConfigurationError, match="SERPAPI_API_KEY"):
        events.search("上海", "2026-12-05", "2026-12-07")

    assert _provider_used(ledger, "serpapi") == 0
