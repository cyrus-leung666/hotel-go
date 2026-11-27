from datetime import date
from pathlib import Path

import pytest

from stay_agent.config import Settings
from stay_agent.product.models import TripBrief
from stay_agent.product.service import ResearchService

SNAPSHOT_ID = "product-2026-11-27"
SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "data" / "snapshots"

BRIEFS = {
    "上海": {
        "party": "带老人",
        "preferences": ["安静", "含早", "近地铁"],
        "origin": "虹桥机场",
        "budget_per_night": 800,
    },
    "广州": {
        "party": "情侣",
        "preferences": ["近地铁", "高评分"],
        "origin": None,
        "budget_per_night": 650,
    },
    "深圳": {
        "party": "朋友",
        "preferences": ["位置优先", "可取消"],
        "origin": None,
        "budget_per_night": 700,
    },
}


def _brief(city: str) -> TripBrief:
    # 快照键包含确切日期，回放必须用录制时的日期；model_construct 跳过
    # “日期必须晚于今天”的校验（录制日期在 2026-12）。
    payload = BRIEFS[city]
    return TripBrief.model_construct(
        city=city,
        checkin=date(2026, 12, 5),
        checkout=date(2026, 12, 7),
        budget_per_night=payload["budget_per_night"],
        party=payload["party"],
        preferences=payload["preferences"],
        origin=payload["origin"],
        notes="",
    )


@pytest.mark.skipif(
    not (SNAPSHOT_DIR / SNAPSHOT_ID).exists(),
    reason="product snapshot not recorded",
)
def test_replay_three_cities():
    for city in BRIEFS:
        settings = Settings()
        settings.fake_llm = True
        settings.data_source = "replay"
        settings.snapshot_id = SNAPSHOT_ID
        settings.snapshot_dir = SNAPSHOT_DIR

        outcome = ResearchService(settings).research(_brief(city))

        assert outcome.status == "ready", (city, outcome.steps)
        assert outcome.card is not None
        assert 1 <= len(outcome.card.hotels) <= 3
        assert outcome.card.disclaimer
        assert any(source["id"] == "src_hotel" for source in outcome.card.sources)
        for hotel in outcome.card.hotels:
            assert hotel.price_cny is not None and hotel.price_cny > 0
            assert hotel.price_source
            assert (
                hotel.booking_url
                == f"/go/{outcome.card.card_id}/{hotel.hotel_id}"
            )
