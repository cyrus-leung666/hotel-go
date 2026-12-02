from __future__ import annotations

import os
import sqlite3
import sys
import time

import pytest
from fastapi.testclient import TestClient

from stay_agent.config import Settings
from stay_agent.product.cache import CacheKey, ProviderCache
from stay_agent.product.quota import QuotaLedger
from stay_agent.web.api import create_app
from stay_agent.web.store import JobStore


def _settings(**overrides):
    values = {
        "web_data_source": "replay",
        "web_snapshot": "product-2026-11-28",
        "serpapi_api_key": "",
        "deepseek_api_key": "",
        "bocha_api_key": "",
        "amap_api_key": "",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _brief():
    return {
        "city": "上海",
        "checkin": "2026-12-05",
        "checkout": "2026-12-07",
        "budget_per_night": 800,
        "party": "带老人",
        "preferences": ["含早"],
        "origin": "虹桥机场",
    }


def _client(tmp_path, **overrides):
    store = JobStore(tmp_path / "web.db")
    app = create_app(
        settings=_settings(**overrides), store=store, seed_example=False
    )
    return TestClient(app), store


def test_config_and_health(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        config = client.get("/api/config").json()
        assert config["mode"] == "replay"
        assert config["cities"] == ["上海", "广州", "深圳"]
        assert config["defaults"]["city"] == "上海"
        assert config["defaults"]["checkin"] == "2026-12-05"
        assert config["live_available"] is False
        assert config["replay_dates"] == {
            "checkin": "2026-12-05",
            "checkout": "2026-12-07",
        }
        assert client.get("/api/health").json()["status"] == "ok"


def test_invalid_brief_returns_structured_error(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        response = client.post("/api/trips/research", json={"city": "北京"})
        assert response.status_code == 400
        body = response.json()
        assert body["error"] == "invalid_brief"
        assert body["next_action"]


def test_replay_job_completes_and_share_works(tmp_path):
    client, store = _client(tmp_path)
    with client:
        response = client.post("/api/trips/research", json=_brief())
        assert response.status_code == 202
        assert response.headers["location"].startswith("/api/trips/")
        job_id = response.json()["job_id"]

        deadline = time.time() + 15
        record = None
        while time.time() < deadline:
            record = store.get(job_id)
            if record.status in ("ready", "partial", "failed"):
                break
            time.sleep(0.05)
        assert record is not None and record.status in ("ready", "partial")
        assert record.card and record.card["hotels"]

        share = client.get(f"/api/share/{record.share_id}")
        assert share.status_code == 200
        assert share.json()["card"]["share_id"] == record.share_id

        job = client.get(f"/api/trips/{job_id}")
        assert job.status_code == 200
        assert job.json()["card"]["hotels"]


def test_sse_replays_finished_job_events(tmp_path):
    client, store = _client(tmp_path)
    job_id = store.create(_brief(), source="replay", snapshot="product-2026-11-28")
    store.finish(
        job_id,
        status="ready",
        steps=[],
        card={"card_id": "card_1", "share_id": "s_1", "hotels": []},
        share_id="s_1",
        error=None,
        next_action=None,
    )
    store.append_event(job_id, {"type": "card_ready", "share_id": "s_1"})

    with client:
        with client.stream("GET", f"/api/trips/{job_id}/stream") as response:
            text = "".join(response.iter_text())

    assert "event: card_ready" in text
    assert "id: 0" in text


def test_share_and_job_not_found(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        assert client.get("/api/share/nope").status_code == 404
        assert client.get("/api/trips/nope").status_code == 404


def test_live_mode_requires_keys(tmp_path):
    client, _ = _client(tmp_path, web_data_source="live", web_fake_llm=False)
    with client:
        response = client.post("/api/trips/research", json=_brief())
        assert response.status_code == 400
        assert response.json()["error"] == "config"


def test_malformed_json_returns_structured_error(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        response = client.post(
            "/api/trips/research",
            content="{nope",
            headers={"content-type": "application/json"},
        )
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_request"


def test_seed_example_share(tmp_path):
    store = JobStore(tmp_path / "web.db")
    app = create_app(settings=_settings(), store=store, seed_example=True)
    client = TestClient(app)
    with client:
        share_id = client.get("/api/config").json()["example_share_id"]
        assert share_id
        share = client.get(f"/api/share/{share_id}")
        assert share.status_code == 200
        assert share.json()["card"]["share_id"] == share_id


def test_sse_last_event_id_resumes_after_delivered(tmp_path):
    client, store = _client(tmp_path)
    job_id = store.create(_brief(), source="replay", snapshot="x")
    store.append_event(job_id, {"type": "step_started", "step": "hotels"})
    store.append_event(job_id, {"type": "card_ready", "share_id": "s_1"})
    store.finish(
        job_id,
        status="ready",
        steps=[],
        card={"card_id": "c", "share_id": "s_1", "hotels": []},
        share_id="s_1",
        error=None,
        next_action=None,
    )

    with client:
        with client.stream(
            "GET",
            f"/api/trips/{job_id}/stream",
            headers={"Last-Event-ID": "0"},
        ) as response:
            text = "".join(response.iter_text())

    assert "id: 1" in text
    assert "id: 0" not in text


def test_sse_finished_job_returns_204_on_reconnect(tmp_path):
    client, store = _client(tmp_path)
    job_id = store.create(_brief(), source="replay", snapshot="x")
    store.append_event(job_id, {"type": "card_ready", "share_id": "s_1"})
    store.finish(
        job_id,
        status="ready",
        steps=[],
        card={"card_id": "c", "share_id": "s_1", "hotels": []},
        share_id="s_1",
        error=None,
        next_action=None,
    )

    with client:
        response = client.get(
            f"/api/trips/{job_id}/stream", headers={"Last-Event-ID": "0"}
        )
        assert response.status_code == 204


def test_explicit_source_replay_is_recorded(tmp_path):
    client, store = _client(tmp_path)
    with client:
        response = client.post("/api/trips/research?source=replay", json=_brief())
        assert response.status_code == 202
        job_id = response.json()["job_id"]
        record = store.get(job_id)
        assert record is not None
        assert record.source == "replay"
        assert record.snapshot == "product-2026-11-28"


def test_explicit_source_live_requires_keys(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        response = client.post("/api/trips/research?source=live", json=_brief())
        assert response.status_code == 400
        assert response.json()["error"] == "config"


def test_unknown_source_is_rejected(tmp_path):
    client, _ = _client(tmp_path)
    with client:
        response = client.post("/api/trips/research?source=synthetic", json=_brief())
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_source"


class _StubService:
    def research(self, brief, *, on_event=None):
        from stay_agent.product.pipeline import ResearchOutcome

        if on_event:
            on_event({"type": "card_ready", "share_id": "s_stub"})
        return ResearchOutcome(status="ready", card=None, steps=[])


def test_live_daily_cap_returns_429(tmp_path):
    from stay_agent.web.jobs import JobRunner

    store = JobStore(tmp_path / "web.db")
    settings = _settings(
        web_data_source="live",
        web_fake_llm=True,
        serpapi_api_key="test",
        amap_api_key="",
        bocha_api_key="",
        cache_db_path=tmp_path / "ops.db",
        serpapi_quota_sync=False,
        research_daily_cap=1,
    )
    runner = JobRunner(store, settings, service_factory=lambda s: _StubService())
    app = create_app(
        settings=settings, store=store, runner=runner, seed_example=False
    )
    client = TestClient(app)
    with client:
        first = client.post("/api/trips/research?source=live", json=_brief())
        second = client.post("/api/trips/research?source=live", json=_brief())
    assert first.status_code == 202
    assert second.status_code == 429
    assert second.json()["error"] == "quota_exhausted"
    assert second.json()["next_action"]


def test_usage_endpoint_shape(tmp_path):
    client, _ = _client(
        tmp_path,
        cache_db_path=tmp_path / "ops.db",
        research_daily_cap=30,
    )
    with client:
        response = client.get("/api/usage")
    assert response.status_code == 200
    body = response.json()
    assert body["period"]
    assert {item["provider"] for item in body["providers"]} >= {"serpapi", "deepseek"}
    assert body["daily"]["research"]["cap"] == 30
    assert "entries" in body["cache"]
    assert body["degraded"] is False
    # Reading usage for a missing database must not create it as a side effect.
    assert not (tmp_path / "ops.db").exists()


def test_usage_does_not_create_tables_in_existing_database(tmp_path):
    db = tmp_path / "ops.db"
    sqlite3.connect(db).close()
    client, _ = _client(tmp_path, cache_db_path=db, research_daily_cap=30)
    with client:
        response = client.get("/api/usage")

    assert response.status_code == 200
    assert response.json()["degraded"] is True
    with sqlite3.connect(db) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert tables == set()


def test_usage_does_not_create_cache_tables_in_quota_only_db(tmp_path):
    db = tmp_path / "ops.db"
    QuotaLedger(db).stats()
    client, _ = _client(tmp_path, cache_db_path=db, research_daily_cap=30)
    with client:
        response = client.get("/api/usage")

    assert response.status_code == 200
    assert response.json()["degraded"] is True
    with sqlite3.connect(db) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "quota_usage" in tables
    assert "cache_entries" not in tables


def test_usage_reads_populated_database(tmp_path):
    db = tmp_path / "ops.db"
    QuotaLedger(db, budgets={"serpapi": 10}).reserve("serpapi")
    ProviderCache(db).put(
        CacheKey.build("bocha", "web-search", {"query": "x"}),
        {"ok": True},
        ttl_s=3600,
        stale_ttl_s=86400,
    )
    client, _ = _client(tmp_path, cache_db_path=db, research_daily_cap=30)
    with client:
        response = client.get("/api/usage")

    assert response.status_code == 200
    body = response.json()
    assert body["degraded"] is False
    used = {item["provider"]: item["used"] for item in body["providers"]}
    assert used["serpapi"] == 1
    assert body["cache"] == {"entries": 1, "fresh": 1, "stale": 0}


def test_usage_degrades_on_corrupt_db(tmp_path):
    corrupt = tmp_path / "ops.db"
    corrupt.write_bytes(b"not a database")
    client, _ = _client(tmp_path, cache_db_path=corrupt, research_daily_cap=12)
    with client:
        response = client.get("/api/usage")
    assert response.status_code == 200
    body = response.json()
    assert body["degraded"] is True
    assert isinstance(body["period"], str) and body["period"]
    assert body["daily"]["research"] == {"used": 0, "cap": 12}
    providers = {item["provider"] for item in body["providers"]}
    assert {"serpapi", "deepseek"} <= providers
    assert body["cache"] == {"entries": 0, "fresh": 0, "stale": 0}


@pytest.mark.skipif(sys.platform == "win32", reason="requires POSIX permission bits")
def test_usage_degrades_on_unreadable_parent_dir(tmp_path):
    ops_dir = tmp_path / "ops"
    ops_dir.mkdir()
    db_path = ops_dir / "ops.db"
    store = JobStore(tmp_path / "web.db")
    app = create_app(
        settings=_settings(cache_db_path=db_path), store=store, seed_example=False
    )
    client = TestClient(app)
    ops_dir.chmod(0o000)
    try:
        try:
            os.listdir(ops_dir)
        except OSError:
            pass
        else:  # e.g. running as root, where permission bits are not enforced
            pytest.skip("permissions are not enforced for this user")
        with client:
            response = client.get("/api/usage")
        assert response.status_code == 200
        body = response.json()
        assert body["degraded"] is True
        assert body["daily"]["research"]["used"] == 0
        assert body["cache"] == {"entries": 0, "fresh": 0, "stale": 0}
    finally:
        ops_dir.chmod(0o700)


def test_live_preflight_returns_503_on_corrupt_db(tmp_path):
    from stay_agent.web.jobs import JobRunner

    corrupt = tmp_path / "ops.db"
    corrupt.write_bytes(b"not a database")
    settings = _settings(
        web_data_source="live",
        web_fake_llm=True,
        serpapi_api_key="test",
        cache_db_path=corrupt,
        serpapi_quota_sync=False,
        research_daily_cap=5,
    )
    store = JobStore(tmp_path / "web.db")
    runner = JobRunner(store, settings, service_factory=lambda s: _StubService())
    app = create_app(
        settings=settings, store=store, runner=runner, seed_example=False
    )
    client = TestClient(app)
    with client:
        response = client.post("/api/trips/research?source=live", json=_brief())
    assert response.status_code == 503
    body = response.json()
    assert body["error"] == "quota_unavailable"
    assert body["message"] == "配额存储暂不可用"
    assert body["next_action"] == "检查 STAY_CACHE_DB_PATH 的数据库文件，或切换到演示快照模式"
