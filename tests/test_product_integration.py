import json
from datetime import date
from pathlib import Path
from urllib.parse import quote

from stay_agent.config import Settings
from stay_agent.product.models import TripBrief
from stay_agent.product.service import ResearchService

SNAPSHOT_ID = "product-2026-11-28"
SNAPSHOT_DIR = Path(__file__).resolve().parents[1] / "data" / "snapshots"
RECORDED_TODAY = date(2026, 11, 28)

BRIEF_PATHS = {
    "上海": Path(__file__).resolve().parents[1] / "briefs" / "shanghai.json",
    "广州": Path(__file__).resolve().parents[1] / "briefs" / "guangzhou.json",
    "深圳": Path(__file__).resolve().parents[1] / "briefs" / "shenzhen.json",
}


def _brief(city: str) -> TripBrief:
    # 快照键包含确切日期，回放必须用录制时的日期；pin 录制当天的 today，
    # 既保留 TripBrief 的全部校验，又不会因演示日期过期而失败。
    payload = json.loads(BRIEF_PATHS[city].read_text(encoding="utf-8"))
    return TripBrief.model_validate(payload, context={"today": RECORDED_TODAY})


def test_snapshot_manifest_and_index_are_consistent():
    root = SNAPSHOT_DIR / SNAPSHOT_ID
    assert root.exists()
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    rows = [
        json.loads(line)
        for line in (root / "index.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    keys = [row["key"] for row in rows]
    assert len(keys) == len(set(keys))
    assert manifest["entries"] == len(keys) == 18
    assert set(manifest["providers"]) == {
        "serpapi-hotels",
        "open-meteo-weather",
        "amap-traffic",
        "serpapi-events",
        "bocha-web",
    }
    for row in rows:
        assert (root / row["file"]).exists()


def test_replay_three_cities():
    for city in BRIEF_PATHS:
        settings = Settings()
        settings.fake_llm = True
        settings.data_source = "replay"
        settings.snapshot_id = SNAPSHOT_ID
        settings.snapshot_dir = SNAPSHOT_DIR

        outcome = ResearchService(settings).research(_brief(city))

        assert outcome.status == "ready", (city, outcome.steps)
        assert outcome.card is not None
        card = outcome.card
        assert len(card.hotels) == 3
        assert card.disclaimer
        source_ids = {source["id"] for source in card.sources}
        assert {
            "src_hotel",
            "src_weather",
            "src_traffic",
            "src_events",
        } <= source_ids
        assert len(
            [source for source in card.sources if source["kind"] == "web"]
        ) == 6
        for hotel in card.hotels:
            assert hotel.price_cny is not None and hotel.price_cny > 0
            assert hotel.price_source == "serpapi-google-hotels"
            expected = f"/go/{card.card_id}/{quote(hotel.hotel_id, safe='')}"
            assert hotel.booking_url == expected
