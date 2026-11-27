from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

from stay_agent.config import Settings
from stay_agent.product.models import TripBrief
from stay_agent.product.service import ResearchService
from stay_agent.sources.base import utc_now

BRIEF_PATHS = [
    Path("briefs/shanghai.json"),
    Path("briefs/guangzhou.json"),
    Path("briefs/shenzhen.json"),
]
SNAPSHOT_ID = "product-2026-11-28"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--force", action="store_true", help="delete an existing snapshot first"
    )
    parser.add_argument(
        "--web", action="store_true", help="record Bocha web research (requires key)"
    )
    args = parser.parse_args()

    settings = Settings()
    settings.fake_llm = True
    settings.data_source = "live"
    settings.record_snapshot = True
    settings.snapshot_id = SNAPSHOT_ID
    if not args.web:
        settings.bocha_api_key = ""
    snapshot_dir = Path(settings.snapshot_dir) / SNAPSHOT_ID
    if snapshot_dir.exists():
        if not args.force:
            raise SystemExit(
                f"{snapshot_dir} exists; pass --force to re-record"
            )
        shutil.rmtree(snapshot_dir)

    service = ResearchService(settings)
    ok_steps: set[str] = set()
    for path in BRIEF_PATHS:
        brief = TripBrief.model_validate(
            json.loads(path.read_text(encoding="utf-8"))
        )
        outcome = service.research(brief)
        print(json.dumps({
            "city": brief.city,
            "status": outcome.status,
            "card": outcome.card.card_id if outcome.card else None,
            "steps": [f"{step.step}:{step.status}" for step in outcome.steps],
        }, ensure_ascii=False))
        if outcome.status != "ready":
            raise SystemExit(f"{brief.city} status={outcome.status}; snapshot aborted")
        ok_steps.update(
            step.step for step in outcome.steps if step.status == "ok"
        )

    if service.store is not None:
        provider_steps = [
            ("serpapi-hotels", {"hotels"}),
            ("open-meteo-weather", {"weather"}),
            ("amap-traffic", {"traffic"}),
            ("serpapi-events", {"events"}),
            ("bocha-web", {"web_1", "web_2"}),
            # article pages are not snapshot-backed yet, so they are not listed.
        ]
        providers = [
            name for name, steps in provider_steps if ok_steps & steps
        ]
        service.store.write_manifest(providers=providers, as_of=utc_now())
        manifest = service.store.dir / "manifest.json"
        print(f"manifest: {manifest} (entries={service.store.entries})")


if __name__ == "__main__":
    main()
