from __future__ import annotations

import json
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
SNAPSHOT_ID = "product-2026-11-27"


def main() -> None:
    settings = Settings()
    settings.fake_llm = True
    settings.data_source = "live"
    settings.record_snapshot = True
    settings.snapshot_id = SNAPSHOT_ID
    service = ResearchService(settings)
    ok_steps: set[str] = set()
    for path in BRIEF_PATHS:
        brief = TripBrief.model_validate(
            json.loads(path.read_text(encoding="utf-8"))
        )
        outcome = service.research(brief)
        ok_steps.update(
            step.step for step in outcome.steps if step.status == "ok"
        )
        print(json.dumps({
            "city": brief.city,
            "status": outcome.status,
            "card": outcome.card.card_id if outcome.card else None,
            "steps": [f"{step.step}:{step.status}" for step in outcome.steps],
        }, ensure_ascii=False))
    if service.store is not None:
        provider_steps = [
            ("serpapi-hotels", {"hotels"}),
            ("open-meteo-weather", {"weather"}),
            ("amap-traffic", {"traffic"}),
            ("serpapi-events", {"events"}),
            ("bocha-web", {"web_1", "web_2"}),
            ("article-pages", {"page_1", "page_2", "page_3"}),
        ]
        providers = [
            name for name, steps in provider_steps if ok_steps & steps
        ]
        service.store.write_manifest(providers=providers, as_of=utc_now())
        print(f"manifest: {service.store.dir / 'manifest.json'}")


if __name__ == "__main__":
    main()
