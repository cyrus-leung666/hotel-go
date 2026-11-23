"""Minimal live smoke test for the free-tier data sources.

Usage:
    .venv/bin/python scripts/live_smoke.py
    .venv/bin/python scripts/live_smoke.py --snapshot real-2026-11-23 --record
"""

from __future__ import annotations

import argparse
from datetime import date, timedelta

from stay_agent.config import Settings
from stay_agent.sources import SourceError, build_sources, utc_now


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", help="snapshot id to record into")
    parser.add_argument("--record", action="store_true", help="record responses")
    parser.add_argument("--checkin", help="YYYY-MM-DD (default: tomorrow)")
    parser.add_argument("--checkout", help="YYYY-MM-DD (default: +3 days)")
    args = parser.parse_args()

    checkin = args.checkin or (date.today() + timedelta(days=1)).isoformat()
    checkout = args.checkout or (date.today() + timedelta(days=3)).isoformat()

    settings = Settings()
    settings.data_source = "live"
    settings.snapshot_id = args.snapshot
    settings.record_snapshot = args.record
    sources = build_sources(settings)
    district = "南山区"

    print(f"live smoke: {checkin}..{checkout} ({district})")
    print(f"serpapi key: {'yes' if settings.serpapi_api_key else 'NO'}")
    print(f"amap key:    {'yes' if settings.amap_api_key else 'NO'}")

    checks = [
        ("weather", lambda: sources.weather.forecast(district, checkin, checkout)),
        ("hotels", lambda: sources.hotels.search(district, checkin, checkout, limit=5)),
        ("events", lambda: sources.events.search(district, checkin, checkout, None)),
        ("traffic", lambda: sources.traffic.route(
            district, "深圳湾口岸", "南山科技园", f"{checkin}T09:00:00+08:00"
        )),
    ]
    failures = 0
    for name, call in checks:
        try:
            payload = call()
        except (SourceError, ValueError) as exc:
            failures += 1
            print(f"- {name}: FAIL {type(exc).__name__}: {exc}")
            continue
        if name == "weather":
            print(f"- weather: OK days={len(payload['days'])} source={payload['source']}")
        elif name == "hotels":
            sample = payload["offers"][0]["name"] if payload["offers"] else "-"
            print(f"- hotels: OK count={payload['count']} sample={sample}")
        elif name == "events":
            sample = payload["events"][0]["title"] if payload["events"] else "-"
            print(f"- events: OK count={payload['count']} sample={sample}")
        else:
            route = payload["routes"][0]
            print(
                f"- traffic: OK {route['distance_km']}km / {route['duration_min']}min "
                f"({route['congestion']})"
            )

    if args.snapshot and args.record and sources.snapshot is not None:
        sources.snapshot.write_manifest(providers=sources.providers, as_of=utc_now())
        print(f"recorded snapshot: {sources.snapshot.dir}")

    print(f"failures: {failures}/4")
    raise SystemExit(1 if failures else 0)


if __name__ == "__main__":
    main()
