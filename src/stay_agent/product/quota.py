from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterator

from ..sources.base import SourceError

logger = logging.getLogger(__name__)

_SYNC_INTERVAL = timedelta(hours=6)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS quota_usage (
    provider TEXT NOT NULL,
    period TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    cost_cny REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (provider, period)
);
CREATE TABLE IF NOT EXISTS quota_sync (
    provider TEXT PRIMARY KEY,
    synced_at TEXT NOT NULL,
    remote_used INTEGER NOT NULL
);
"""


class QuotaDecision(str, Enum):
    ALLOW = "allow"
    DEGRADE = "degrade"


class QuotaExhausted(SourceError):
    def __init__(self, provider: str, *, next_action: str) -> None:
        super().__init__(f"quota exhausted for {provider}")
        self.provider = provider
        self.next_action = next_action
        self.retryable = False


def _serpapi_account(api_key: str) -> dict[str, Any]:
    import httpx

    with httpx.Client(timeout=10.0) as client:
        response = client.get(
            "https://serpapi.com/account", params={"api_key": api_key}
        )
        response.raise_for_status()
        payload = response.json()
        return payload if isinstance(payload, dict) else {}


class QuotaLedger:
    def __init__(
        self,
        db_path: Path | str,
        *,
        budgets: dict[str, int] | None = None,
        cost_budgets: dict[str, float] | None = None,
        daily_caps: dict[str, int] | None = None,
        clock: Callable[[], datetime] | None = None,
        sync_client: Callable[[str], dict[str, Any]] | None = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.budgets = dict(budgets or {})
        self.cost_budgets = dict(cost_budgets or {})
        self.daily_caps = dict(daily_caps or {})
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._sync_client = sync_client or _serpapi_account
        self._init_schema()

    @classmethod
    def from_settings(cls, settings: Any) -> "QuotaLedger":
        return cls(
            settings.cache_db_path,
            budgets={
                "serpapi": settings.serpapi_monthly_budget,
                "bocha": settings.bocha_monthly_budget,
            },
            cost_budgets={"deepseek": settings.deepseek_monthly_budget_cny},
            daily_caps={"research": settings.research_daily_cap},
        )

    def _connect(self):
        conn = sqlite3.connect(self.db_path, timeout=5.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
        finally:
            conn.close()

    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()

    def _now(self) -> datetime:
        return self._clock().astimezone(timezone.utc)

    def _month_period(self) -> str:
        return self._now().strftime("%Y-%m")

    def _day_period(self) -> str:
        return self._now().strftime("%Y-%m-%d")

    def reserve(self, provider: str, units: int = 1) -> QuotaDecision:
        budget = int(self.budgets.get(provider, 0) or 0)
        period = self._month_period()
        with self._tx() as conn:
            row = conn.execute(
                "SELECT used FROM quota_usage WHERE provider=? AND period=?",
                (provider, period),
            ).fetchone()
            used = int(row["used"]) if row else 0
            if budget > 0 and used >= budget:
                return QuotaDecision.DEGRADE
            conn.execute(
                """
                INSERT INTO quota_usage (provider, period, used, cost_cny)
                VALUES (?,?,?,0)
                ON CONFLICT(provider, period) DO UPDATE SET used = used + excluded.used
                """,
                (provider, period, units),
            )
            return QuotaDecision.ALLOW

    def reserve_daily(self, key: str = "research") -> QuotaDecision:
        cap = int(self.daily_caps.get(key, 0) or 0)
        if cap <= 0:
            return QuotaDecision.ALLOW
        period = f"day:{self._day_period()}"
        with self._tx() as conn:
            row = conn.execute(
                "SELECT used FROM quota_usage WHERE provider=? AND period=?",
                (f"daily:{key}", period),
            ).fetchone()
            used = int(row["used"]) if row else 0
            if used >= cap:
                return QuotaDecision.DEGRADE
            conn.execute(
                """
                INSERT INTO quota_usage (provider, period, used, cost_cny)
                VALUES (?,?,1,0)
                ON CONFLICT(provider, period) DO UPDATE SET used = used + 1
                """,
                (f"daily:{key}", period),
            )
            return QuotaDecision.ALLOW

    def cost_decision(self, provider: str, estimate: float) -> QuotaDecision:
        budget = float(self.cost_budgets.get(provider, 0.0) or 0.0)
        if budget <= 0:
            return QuotaDecision.ALLOW
        period = self._month_period()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT cost_cny FROM quota_usage WHERE provider=? AND period=?",
                (provider, period),
            ).fetchone()
        finally:
            conn.close()
        used = float(row["cost_cny"]) if row else 0.0
        return QuotaDecision.DEGRADE if used + estimate > budget else QuotaDecision.ALLOW

    def record_cost(self, provider: str, cost_cny: float) -> None:
        if cost_cny <= 0:
            return
        period = self._month_period()
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO quota_usage (provider, period, used, cost_cny)
                VALUES (?,?,0,?)
                ON CONFLICT(provider, period) DO UPDATE SET cost_cny = cost_cny + excluded.cost_cny
                """,
                (provider, period, cost_cny),
            )

    def maybe_sync_serpapi(self, api_key: str) -> None:
        if not api_key:
            return
        now = self._now()
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT synced_at FROM quota_sync WHERE provider='serpapi'"
            ).fetchone()
        finally:
            conn.close()
        if row is not None:
            synced_at = datetime.fromisoformat(row["synced_at"])
            if now - synced_at < _SYNC_INTERVAL:
                return
        try:
            payload = self._sync_client(api_key)
        except Exception:  # noqa: BLE001 - sync must never break research
            logger.warning("serpapi quota sync failed", exc_info=True)
            return
        remote = payload.get("this_month_usage")
        if not isinstance(remote, int) or remote < 0:
            return
        period = self._month_period()
        with self._tx() as conn:
            conn.execute(
                """
                INSERT INTO quota_usage (provider, period, used, cost_cny)
                VALUES ('serpapi', ?, ?, 0)
                ON CONFLICT(provider, period) DO UPDATE SET
                    used = CASE WHEN used < excluded.used THEN excluded.used ELSE used END
                """,
                (period, remote),
            )
            conn.execute(
                "INSERT OR REPLACE INTO quota_sync (provider, synced_at, remote_used) VALUES ('serpapi',?,?)",
                (now.isoformat(), remote),
            )

    def stats(self) -> dict[str, Any]:
        period = self._month_period()
        conn = self._connect()
        try:
            rows = {
                row["provider"]: row
                for row in conn.execute(
                    "SELECT provider, used, cost_cny FROM quota_usage WHERE period=?",
                    (period,),
                )
            }
            daily_row = conn.execute(
                "SELECT used FROM quota_usage WHERE provider='daily:research' AND period=?",
                (f"day:{self._day_period()}",),
            ).fetchone()
            sync_row = conn.execute(
                "SELECT synced_at, remote_used FROM quota_sync WHERE provider='serpapi'"
            ).fetchone()
        finally:
            conn.close()
        providers = []
        for name in sorted(set(self.budgets) | set(self.cost_budgets) | set(rows)):
            row = rows.get(name)
            providers.append(
                {
                    "provider": name,
                    "used": int(row["used"]) if row else 0,
                    "budget": int(self.budgets[name]) if name in self.budgets else None,
                    "cost_cny": round(float(row["cost_cny"]), 4) if row else 0.0,
                    "budget_cny": (
                        float(self.cost_budgets[name])
                        if name in self.cost_budgets
                        else None
                    ),
                }
            )
        return {
            "period": period,
            "providers": providers,
            "daily": {
                "research": {
                    "used": int(daily_row["used"]) if daily_row else 0,
                    "cap": int(self.daily_caps.get("research", 0)),
                }
            },
            "synced_at": sync_row["synced_at"] if sync_row else None,
        }
