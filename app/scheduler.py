from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.pipeline import RefreshManager

_JOB_ID = "refresh"


class RefreshScheduler:
    """Runs the refresh manager on a recurring interval."""

    def __init__(self, manager: RefreshManager, get_interval_hours: Callable[[], float]) -> None:
        self._manager = manager
        self._get_interval_hours = get_interval_hours
        self._scheduler: AsyncIOScheduler | None = None

    async def _fire(self) -> None:
        # Must stay a coroutine function: AsyncIOExecutor runs sync jobs in a thread pool,
        # where RefreshManager.request (asyncio.create_task) would fail.
        self._manager.request("schedule")

    def _add_job(self) -> None:
        if self._scheduler is None:
            return
        self._scheduler.add_job(
            self._fire,
            "interval",
            hours=self._get_interval_hours(),
            id=_JOB_ID,
            replace_existing=True,
        )

    def start(self) -> None:
        if self._scheduler is not None and self._scheduler.running:
            return
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._scheduler.start()
        self._add_job()

    def reschedule(self) -> None:
        if self._scheduler is None or not self._scheduler.running:
            return
        if self._scheduler.get_job(_JOB_ID) is not None:
            self._scheduler.remove_job(_JOB_ID)
        self._add_job()

    def shutdown(self) -> None:
        scheduler = self._scheduler
        self._scheduler = None
        if scheduler is not None and scheduler.running:
            scheduler.shutdown()

    @property
    def next_run_time(self) -> datetime | None:
        if self._scheduler is None or not self._scheduler.running:
            return None
        job = self._scheduler.get_job(_JOB_ID)
        if job is None:
            return None
        return job.next_run_time
