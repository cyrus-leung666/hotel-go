from __future__ import annotations

import httpx
import pytest

from stay_agent.sources import (
    SnapshotMissing,
    SnapshotStore,
    SourceError,
    fetch_json,
    snapshot_key,
)


def test_snapshot_key_is_stable_and_order_independent():
    first = snapshot_key(
        "weather", "forecast", {"district": "南山区", "checkin": "2026-12-20"}
    )
    second = snapshot_key(
        "weather", "forecast", {"checkin": "2026-12-20", "district": "南山区"}
    )

    assert first == second
    assert first != snapshot_key(
        "weather", "forecast", {"district": "福田区", "checkin": "2026-12-20"}
    )


def test_snapshot_record_and_replay(tmp_path):
    payload = {"source": "synthetic", "days": [{"date": "2026-12-20"}]}
    record = SnapshotStore(tmp_path, "demo", record=True)
    record.put("k1", payload)
    record.write_manifest(["open-meteo"], as_of="2026-11-23T00:00:00+08:00")

    replay = SnapshotStore(tmp_path, "demo")

    assert replay.get("k1") == payload
    manifest = (tmp_path / "demo" / "manifest.json").read_text(encoding="utf-8")
    assert '"entries": 1' in manifest


def test_snapshot_record_dedupes_repeated_keys(tmp_path):
    record = SnapshotStore(tmp_path, "demo", record=True)
    record.put("k1", {"n": 1})
    record.put("k1", {"n": 2})

    lines = (tmp_path / "demo" / "index.jsonl").read_text(encoding="utf-8").splitlines()

    assert len(lines) == 1
    assert SnapshotStore(tmp_path, "demo").get("k1") == {"n": 2}


def test_snapshot_missing_key_raises(tmp_path):
    record = SnapshotStore(tmp_path, "demo", record=True)
    record.put("k1", {"ok": True})
    record.write_manifest(["open-meteo"], as_of="2026-11-23T00:00:00+08:00")

    replay = SnapshotStore(tmp_path, "demo")

    with pytest.raises(SnapshotMissing):
        replay.get("missing")


def test_snapshot_without_index_raises(tmp_path):
    with pytest.raises(SnapshotMissing):
        SnapshotStore(tmp_path, "missing")


def test_fetch_json_retries_429_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, json={"error": "rate limited"})
        return httpx.Response(200, json={"ok": True})

    payload = fetch_json(
        "https://example.test/data",
        transport=httpx.MockTransport(handler),
    )

    assert payload == {"ok": True}
    assert calls["n"] == 2


def test_fetch_json_does_not_retry_404():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(404, text="not found")

    with pytest.raises(SourceError):
        fetch_json(
            "https://example.test/data",
            transport=httpx.MockTransport(handler),
        )

    assert calls["n"] == 1
