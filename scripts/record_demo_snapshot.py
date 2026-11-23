"""Create a demo replay snapshot from the deterministic synthetic context.

This is a stopgap so the replay path can be exercised without API keys. Replace
it with a real recorded snapshot once SerpApi/Amap keys are configured:

    stay-agent eval --suite scenarios/live_replay.yaml --source live \
      --snapshot real-2026-11-23 --record --fake
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from stay_agent.sources import SnapshotStore, snapshot_key
from stay_agent.sources.synthetic import SyntheticContext

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_ID = "demo-shenzhen"


def dates_between(checkin: str, checkout: str) -> list[str]:
    start = date.fromisoformat(checkin)
    end = date.fromisoformat(checkout)
    return [(start + timedelta(days=i)).isoformat() for i in range((end - start).days)]


def main() -> None:
    context = SyntheticContext(ROOT / "data" / "synthetic_context.json")
    store = SnapshotStore(ROOT / "data" / "snapshots", SNAPSHOT_ID, record=True)
    as_of = context.as_of

    weather_args = {"district": "南山区", "checkin": "2026-12-20", "checkout": "2026-12-22"}
    weather = context.weather("南山区", dates_between("2026-12-20", "2026-12-22"))
    weather.update({"source": "demo-snapshot", "fetched_at": as_of})
    store.put(snapshot_key("open-meteo", "forecast", weather_args), weather)

    traffic_args = {
        "district": "南山区",
        "origin": "深圳湾口岸",
        "destination": "南山科技园",
        "depart_at": "2026-12-20T09:00:00+08:00",
    }
    traffic = context.traffic(
        "南山区", "深圳湾口岸", "南山科技园", traffic_args["depart_at"]
    )
    traffic.update({"source": "demo-snapshot", "fetched_at": as_of})
    store.put(snapshot_key("amap", "route", traffic_args), traffic)

    events_args = {
        "district": "南山区",
        "start": "2026-12-20",
        "end": "2026-12-23",
        "category": "",
    }
    events = context.events("南山区", "2026-12-20", "2026-12-23", None)
    events.update({"source": "demo-snapshot", "fetched_at": as_of})
    store.put(snapshot_key("serpapi-google-events", "search", events_args), events)

    hotel_args = {
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
        "max_price": 500,
        "min_rating": 4.5,
        "brand": "",
        "limit": 3,
    }
    offers = [
        {
            "id": "h1",
            "name": "南山湾景酒店",
            "district": "南山区",
            "brand": "湾景",
            "rating": 4.7,
            "room_type": "高级大床房",
            "breakfast": True,
            "cancelable": True,
            "price": 388.07,
            "link": "https://example.test/h1",
        },
        {
            "id": "h2",
            "name": "前海云栖酒店",
            "district": "南山区",
            "brand": "云栖",
            "rating": 4.6,
            "room_type": "标准大床房",
            "breakfast": False,
            "cancelable": True,
            "price": 402.47,
            "link": "https://example.test/h2",
        },
    ]
    hotels = {
        "district": "南山区",
        "checkin": "2026-12-20",
        "checkout": "2026-12-22",
        "count": len(offers),
        "offers": offers,
        "source": "demo-snapshot",
        "fetched_at": as_of,
        "note": "Demo snapshot generated from synthetic data; replace with a real SerpApi capture.",
    }
    store.put(snapshot_key("serpapi-google-hotels", "search", hotel_args), hotels)

    store.write_manifest(
        providers=["demo-snapshot"],
        as_of=as_of,
    )
    print(f"wrote demo snapshot: {ROOT / 'data' / 'snapshots' / SNAPSHOT_ID}")


if __name__ == "__main__":
    main()
