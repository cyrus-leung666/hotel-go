from __future__ import annotations

import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from typing import Any, Callable

from ..config import Settings
from ..product.models import TripBrief
from ..product.service import ResearchService
from .contracts import TERMINAL_STATUSES, ResearchServiceLike
from .store import JobStore

logger = logging.getLogger(__name__)

TERMINAL_EVENT_TYPES = {"card_ready", "research_failed"}


class JobRunner:
    """Run research jobs off the request thread and persist SSE events.

    Pipeline ``on_event`` callbacks run under a lock and must be non-blocking,
    so each job gets a queue and a dedicated writer thread: the callback only
    enqueues, SQLite writes happen outside the pipeline lock.
    """

    def __init__(
        self,
        store: JobStore,
        settings: Settings | None,
        *,
        service_factory: Callable[[Settings | None], ResearchServiceLike] | None = None,
        max_workers: int | None = None,
    ) -> None:
        self.store = store
        self.settings = settings
        self._factory = service_factory or ResearchService
        workers = max_workers or (
            settings.web_max_workers if settings is not None else 2
        )
        self._executor = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="stay-web"
        )

    def submit(
        self,
        brief: TripBrief,
        *,
        source: str,
        snapshot: str | None,
        settings: Settings | None = None,
    ) -> str:
        job_id = self.store.create(
            brief.model_dump(mode="json"), source=source, snapshot=snapshot
        )
        self._executor.submit(self._run, job_id, brief, settings or self.settings)
        return job_id

    def _run(
        self, job_id: str, brief: TripBrief, settings: Settings | None
    ) -> None:
        self.store.set_status(job_id, "researching")
        events: queue.Queue[dict[str, Any] | None] = queue.Queue()
        writer = threading.Thread(
            target=self._drain_events,
            args=(job_id, events),
            name=f"stay-web-events-{job_id}",
            daemon=True,
        )
        writer.start()

        try:
            service = self._factory(settings)
            outcome = service.research(
                brief, on_event=lambda event: self._enqueue(events, event)
            )
        except Exception as exc:  # noqa: BLE001 - surface as a failed job
            events.put(None)
            writer.join()
            self._finish_failed(
                job_id,
                f"研究服务异常：{exc}",
                "检查服务配置后重试",
            )
            return

        events.put(None)
        writer.join()

        if outcome.status not in TERMINAL_STATUSES:
            self._finish_failed(
                job_id,
                f"研究返回了未知状态：{outcome.status}",
                "重新提交行程简报",
            )
            return

        card = (
            outcome.card.model_dump(mode="json")
            if outcome.card is not None
            else None
        )
        share_id = outcome.card.share_id if outcome.card is not None else None
        failed_step = next(
            (step for step in reversed(outcome.steps) if step.status != "ok"),
            None,
        )
        self.store.finish(
            job_id,
            status=outcome.status,
            steps=[asdict(step) for step in outcome.steps],
            card=card,
            share_id=share_id,
            error=outcome.error,
            next_action=outcome.next_action,
        )
        # Terminal events are emitted only after the card/status is durable.
        self.store.append_event(
            job_id,
            (
                {
                    "type": "card_ready",
                    "status": outcome.status,
                    "card_id": str(card.get("card_id") or ""),
                    "share_id": share_id,
                }
                if card is not None
                else {
                    "type": "research_failed",
                    "step": failed_step.step if failed_step is not None else None,
                    "error": outcome.error or "研究失败",
                    "next_action": outcome.next_action,
                    "retryable": (
                        failed_step.retryable if failed_step is not None else False
                    ),
                }
            ),
        )

    @staticmethod
    def _enqueue(
        events: queue.Queue[dict[str, Any] | None], event: dict[str, Any]
    ) -> None:
        if not isinstance(event, dict):
            return
        if event.get("type") in TERMINAL_EVENT_TYPES:
            return
        events.put_nowait(dict(event))

    def _drain_events(
        self, job_id: str, events: queue.Queue[dict[str, Any] | None]
    ) -> None:
        while True:
            event = events.get()
            if event is None:
                return
            try:
                self.store.append_event(job_id, event)
            except Exception:  # noqa: BLE001 - never kill the research job
                logger.warning("failed to persist event for %s", job_id, exc_info=True)

    def _finish_failed(
        self, job_id: str, error: str, next_action: str | None
    ) -> None:
        self.store.finish(
            job_id,
            status="failed",
            steps=[],
            card=None,
            share_id=None,
            error=error,
            next_action=next_action,
        )
        self.store.append_event(
            job_id,
            {
                "type": "research_failed",
                "error": error,
                "next_action": next_action,
                "retryable": False,
            },
        )

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)
