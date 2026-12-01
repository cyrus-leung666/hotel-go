from __future__ import annotations

from datetime import datetime, timezone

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
