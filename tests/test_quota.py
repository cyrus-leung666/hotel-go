from __future__ import annotations

import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import pytest

from stay_agent.product.quota import QuotaDecision, QuotaLedger


class Clock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 30, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        return self.now


def test_monthly_budget_boundary(tmp_path):
    clock = Clock()
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 2},
        clock=clock,
    )
    assert ledger.reserve("serpapi") == QuotaDecision.ALLOW
    assert ledger.reserve("serpapi") == QuotaDecision.ALLOW
    assert ledger.reserve("serpapi") == QuotaDecision.DEGRADE
    assert ledger.reserve("serpapi") == QuotaDecision.DEGRADE


def test_month_rollover_resets_usage(tmp_path):
    clock = Clock()
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={"serpapi": 1}, clock=clock)
    assert ledger.reserve("serpapi") == QuotaDecision.ALLOW
    assert ledger.reserve("serpapi") == QuotaDecision.DEGRADE
    clock.now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    assert ledger.reserve("serpapi") == QuotaDecision.ALLOW


def test_unbudgeted_provider_always_allows(tmp_path):
    ledger = QuotaLedger(tmp_path / "ops.db", budgets={})
    assert ledger.reserve("article") == QuotaDecision.ALLOW


def test_daily_cap(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db", daily_caps={"research": 1}, clock=Clock()
    )
    assert ledger.reserve_daily("research") == QuotaDecision.ALLOW
    assert ledger.reserve_daily("research") == QuotaDecision.DEGRADE


def test_cost_budget_records_and_degrades(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db", cost_budgets={"deepseek": 1.0}, clock=Clock()
    )
    assert ledger.cost_decision("deepseek", 0.6) == QuotaDecision.ALLOW
    ledger.record_cost("deepseek", 0.6)
    assert ledger.cost_decision("deepseek", 0.6) == QuotaDecision.DEGRADE


def test_serpapi_sync_takes_max_and_throttles(tmp_path):
    calls: list[str] = []

    def sync_client(api_key: str) -> dict:
        calls.append(api_key)
        return {"this_month_usage": 33}

    clock = Clock()
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 240},
        clock=clock,
        sync_client=sync_client,
    )
    ledger.maybe_sync_serpapi("key")
    used = {item["provider"]: item["used"] for item in ledger.stats()["providers"]}
    assert used["serpapi"] == 33
    ledger.maybe_sync_serpapi("key")  # throttled
    assert calls == ["key"]


def test_stats_shape(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 240, "bocha": 300},
        cost_budgets={"deepseek": 20.0},
        daily_caps={"research": 30},
        clock=Clock(),
    )
    ledger.reserve("serpapi")
    ledger.record_cost("deepseek", 0.0127)
    stats = ledger.stats()
    assert stats["period"] == "2026-11"
    assert {item["provider"] for item in stats["providers"]} == {
        "serpapi", "bocha", "deepseek"
    }
    assert stats["daily"]["research"] == {"used": 0, "cap": 30}


def test_serpapi_sync_failure_does_not_raise_or_leak_key(tmp_path, caplog):
    def sync_client(api_key: str) -> dict:
        raise RuntimeError(f"boom {api_key}")

    ledger = QuotaLedger(
        tmp_path / "ops.db", clock=Clock(), sync_client=sync_client
    )
    with caplog.at_level(logging.WARNING):
        ledger.maybe_sync_serpapi("sk-secret-123")
    assert "RuntimeError" in caplog.text
    assert "sk-secret-123" not in caplog.text


def test_serpapi_sync_none_payload_ignored(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 240},
        clock=Clock(),
        sync_client=lambda key: None,
    )
    ledger.maybe_sync_serpapi("key")
    stats = ledger.stats()
    used = {item["provider"]: item["used"] for item in stats["providers"]}
    assert used["serpapi"] == 0
    assert stats["synced_at"] is None


def test_serpapi_sync_bool_usage_ignored(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 240},
        clock=Clock(),
        sync_client=lambda key: {"this_month_usage": True},
    )
    ledger.maybe_sync_serpapi("key")
    stats = ledger.stats()
    used = {item["provider"]: item["used"] for item in stats["providers"]}
    assert used["serpapi"] == 0
    assert stats["synced_at"] is None


def test_serpapi_sync_recovers_from_corrupt_synced_at(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 240},
        clock=Clock(),
        sync_client=lambda key: {"this_month_usage": 33},
    )
    conn = sqlite3.connect(tmp_path / "ops.db")
    conn.execute(
        "INSERT OR REPLACE INTO quota_sync (provider, synced_at, remote_used) "
        "VALUES ('serpapi','not-a-date',0)"
    )
    conn.commit()
    conn.close()
    ledger.maybe_sync_serpapi("key")
    stats = ledger.stats()
    used = {item["provider"]: item["used"] for item in stats["providers"]}
    assert used["serpapi"] == 33
    assert stats["synced_at"] is not None


def test_serpapi_sync_throttles_naive_synced_at(tmp_path):
    calls: list[str] = []

    def sync_client(api_key: str) -> dict:
        calls.append(api_key)
        return {"this_month_usage": 33}

    ledger = QuotaLedger(
        tmp_path / "ops.db", clock=Clock(), sync_client=sync_client
    )
    conn = sqlite3.connect(tmp_path / "ops.db")
    conn.execute(
        "INSERT OR REPLACE INTO quota_sync (provider, synced_at, remote_used) "
        "VALUES ('serpapi',?,0)",
        (datetime(2026, 11, 29, 23, 0).isoformat(),),
    )
    conn.commit()
    conn.close()
    ledger.maybe_sync_serpapi("key")
    assert calls == []


def test_serpapi_sync_keeps_higher_local_usage(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 240},
        clock=Clock(),
        sync_client=lambda key: {"this_month_usage": 33},
    )
    assert ledger.reserve("serpapi", units=40) == QuotaDecision.ALLOW
    ledger.maybe_sync_serpapi("key")
    used = {item["provider"]: item["used"] for item in ledger.stats()["providers"]}
    assert used["serpapi"] == 40


def test_serpapi_sync_skips_cross_month_sync(tmp_path):
    clock = Clock()

    def sync_client(api_key: str) -> dict:
        clock.now = datetime(2026, 12, 1, tzinfo=timezone.utc)
        return {"this_month_usage": 100}

    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 240},
        clock=clock,
        sync_client=sync_client,
    )
    ledger.maybe_sync_serpapi("key")
    stats = ledger.stats()
    assert stats["period"] == "2026-12"
    used = {item["provider"]: item["used"] for item in stats["providers"]}
    assert used["serpapi"] == 0
    assert stats["synced_at"] is None


def test_reserve_rejects_non_positive_units(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db", budgets={"serpapi": 5}, clock=Clock()
    )
    with pytest.raises(ValueError):
        ledger.reserve("serpapi", units=0)
    with pytest.raises(ValueError):
        ledger.reserve("serpapi", units=-3)


def test_reserve_oversized_units_degrades_without_counting(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db", budgets={"serpapi": 5}, clock=Clock()
    )
    assert ledger.reserve("serpapi", units=1000) == QuotaDecision.DEGRADE
    used = {item["provider"]: item["used"] for item in ledger.stats()["providers"]}
    assert used["serpapi"] == 0


def test_reserve_exact_remaining_units(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db", budgets={"serpapi": 5}, clock=Clock()
    )
    assert ledger.reserve("serpapi", units=2) == QuotaDecision.ALLOW
    assert ledger.reserve("serpapi", units=3) == QuotaDecision.ALLOW
    assert ledger.reserve("serpapi") == QuotaDecision.DEGRADE


def test_reserve_is_atomic_under_contention(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db", budgets={"serpapi": 3}, clock=Clock()
    )

    def attempt(_: int) -> QuotaDecision:
        return ledger.reserve("serpapi")

    with ThreadPoolExecutor(max_workers=8) as pool:
        decisions = list(pool.map(attempt, range(8)))

    assert decisions.count(QuotaDecision.ALLOW) == 3
    assert decisions.count(QuotaDecision.DEGRADE) == 5
    used = {item["provider"]: item["used"] for item in ledger.stats()["providers"]}
    assert used["serpapi"] == 3


def test_cost_validation_rejects_non_finite(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db", cost_budgets={"deepseek": 1.0}, clock=Clock()
    )
    for value in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            ledger.record_cost("deepseek", value)
        with pytest.raises(ValueError):
            ledger.cost_decision("deepseek", value)
    assert ledger.cost_decision("deepseek", 0.5) == QuotaDecision.ALLOW


def test_refund_reduces_used_but_never_below_zero(tmp_path):
    ledger = QuotaLedger(
        tmp_path / "ops.db",
        budgets={"serpapi": 2},
        clock=Clock(),
    )
    assert ledger.reserve("serpapi") == QuotaDecision.ALLOW
    assert ledger.reserve("serpapi") == QuotaDecision.ALLOW
    used = {item["provider"]: item["used"] for item in ledger.stats()["providers"]}
    assert used["serpapi"] == 2

    ledger.refund("serpapi")
    used = {item["provider"]: item["used"] for item in ledger.stats()["providers"]}
    assert used["serpapi"] == 1

    ledger.refund("serpapi")
    ledger.refund("serpapi")
    used = {item["provider"]: item["used"] for item in ledger.stats()["providers"]}
    assert used["serpapi"] == 0


def test_readonly_ledger_does_not_create_schema(tmp_path):
    db = tmp_path / "ops.db"
    sqlite3.connect(db).close()
    ledger = QuotaLedger(db, readonly=True)

    with pytest.raises(sqlite3.Error):
        ledger.stats()

    with sqlite3.connect(db) as conn:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert tables == set()
