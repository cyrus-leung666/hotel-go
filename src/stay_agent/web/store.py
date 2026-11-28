from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..sources.base import utc_now


@dataclass(frozen=True)
class JobRecord:
    id: str
    status: str
    source: str
    snapshot: str | None
    brief: dict[str, Any]
    steps: list[dict[str, Any]]
    card: dict[str, Any] | None
    share_id: str | None
    events: list[dict[str, Any]]
    error: str | None
    next_action: str | None
    created_at: str
    updated_at: str


def _loads(value: Any, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class JobStore:
    """SQLite-backed job/event store for the web MVP.

    One row per research job. Events are stored as a JSON array so SSE can
    replay them after reconnects without an in-memory bus.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self) -> None:
        now = utc_now()
        with self._connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS web_jobs (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    source TEXT NOT NULL,
                    snapshot TEXT,
                    brief_json TEXT NOT NULL,
                    steps_json TEXT NOT NULL DEFAULT '[]',
                    card_json TEXT,
                    share_id TEXT,
                    events_json TEXT NOT NULL DEFAULT '[]',
                    error TEXT,
                    next_action TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_web_jobs_share "
                "ON web_jobs(share_id) WHERE share_id IS NOT NULL"
            )
            # A restart cannot resume in-flight jobs; make the failure explicit
            # and append a terminal SSE event so clients stop waiting.
            stale = conn.execute(
                "SELECT id, events_json FROM web_jobs "
                "WHERE status IN ('queued', 'researching')"
            ).fetchall()
            for row in stale:
                events = _loads(row["events_json"], [])
                events.append(
                    {
                        "type": "research_failed",
                        "error": "服务重启，请重新发起",
                        "next_action": "重新提交行程简报",
                        "retryable": False,
                        "id": len(events),
                    }
                )
                conn.execute(
                    "UPDATE web_jobs SET status='failed', error=?, next_action=?, "
                    "events_json=?, updated_at=? WHERE id=?",
                    (
                        "服务重启，请重新发起",
                        "重新提交行程简报",
                        _dumps(events),
                        now,
                        row["id"],
                    ),
                )

    def create(
        self, brief: dict[str, Any], *, source: str, snapshot: str | None
    ) -> str:
        job_id = f"job_{uuid4().hex}"
        now = utc_now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO web_jobs (
                    id, status, source, snapshot, brief_json, steps_json,
                    card_json, share_id, events_json, error, next_action,
                    created_at, updated_at
                ) VALUES (?, 'queued', ?, ?, ?, '[]', NULL, NULL, '[]', NULL, NULL, ?, ?)
                """,
                (job_id, source, snapshot, _dumps(brief), now, now),
            )
        return job_id

    def get(self, job_id: str) -> JobRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM web_jobs WHERE id = ?", (job_id,)
            ).fetchone()
        return self._record(row) if row is not None else None

    def set_status(self, job_id: str, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE web_jobs SET status=?, updated_at=? WHERE id=?",
                (status, utc_now(), job_id),
            )

    def append_event(self, job_id: str, event: dict[str, Any]) -> int:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT events_json FROM web_jobs WHERE id=?", (job_id,)
            ).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError(job_id)
            events = _loads(row["events_json"], [])
            stored = dict(event)
            stored["id"] = len(events)
            events.append(stored)
            conn.execute(
                "UPDATE web_jobs SET events_json=?, updated_at=? WHERE id=?",
                (_dumps(events), utc_now(), job_id),
            )
            conn.commit()
            return stored["id"]

    def finish(
        self,
        job_id: str,
        *,
        status: str,
        steps: list[dict[str, Any]],
        card: dict[str, Any] | None,
        share_id: str | None,
        error: str | None,
        next_action: str | None,
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE web_jobs SET
                    status=?, steps_json=?, card_json=?, share_id=?,
                    error=?, next_action=?, updated_at=?
                WHERE id=?
                """,
                (
                    status,
                    _dumps(steps),
                    _dumps(card) if card is not None else None,
                    share_id,
                    error,
                    next_action,
                    utc_now(),
                    job_id,
                ),
            )

    def find_by_share(self, share_id: str) -> JobRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM web_jobs WHERE share_id = ?", (share_id,)
            ).fetchone()
        return self._record(row) if row is not None else None

    def seed_example(self, result: dict[str, Any]) -> str | None:
        """Insert the bundled example card as a read-only share (idempotent)."""
        card = result.get("card") if isinstance(result, dict) else None
        if not isinstance(card, dict):
            return None
        share_id = str(card.get("share_id") or "").strip() or None
        if not share_id:
            return None
        now = utc_now()
        status = str(result.get("status") or "ready")
        source = str(result.get("source") or "replay")
        snapshot = result.get("snapshot")
        steps = result.get("steps") or []
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM web_jobs WHERE share_id = ?", (share_id,)
            ).fetchone()
            if existing is not None:
                return share_id
            example = conn.execute(
                "SELECT id FROM web_jobs WHERE id = 'example'"
            ).fetchone()
            if example is None:
                conn.execute(
                    """
                    INSERT INTO web_jobs (
                        id, status, source, snapshot, brief_json, steps_json,
                        card_json, share_id, events_json, error, next_action,
                        created_at, updated_at
                    ) VALUES ('example', ?, ?, ?, '{}', ?, ?, ?, '[]', NULL, NULL, ?, ?)
                    """,
                    (
                        status,
                        source,
                        snapshot,
                        _dumps(steps),
                        _dumps(card),
                        share_id,
                        now,
                        now,
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE web_jobs SET status=?, source=?, snapshot=?,
                        steps_json=?, card_json=?, share_id=?, updated_at=?
                    WHERE id='example'
                    """,
                    (
                        status,
                        source,
                        snapshot,
                        _dumps(steps),
                        _dumps(card),
                        share_id,
                        now,
                    ),
                )
        return share_id

    @staticmethod
    def _record(row: sqlite3.Row) -> JobRecord:
        return JobRecord(
            id=row["id"],
            status=row["status"],
            source=row["source"],
            snapshot=row["snapshot"],
            brief=_loads(row["brief_json"], {}),
            steps=_loads(row["steps_json"], []),
            card=_loads(row["card_json"], None),
            share_id=row["share_id"],
            events=_loads(row["events_json"], []),
            error=row["error"],
            next_action=row["next_action"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )
