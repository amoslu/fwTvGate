import asyncio
from datetime import datetime, timedelta, timezone

from app.pipeline import RefreshManager
from app.scheduler import RefreshScheduler


async def test_scheduler_fires_and_reschedules():
    calls = []

    async def run_fn(trigger):
        calls.append(trigger)
        return {}

    m = RefreshManager(run_fn)
    interval = {"hours": 6}
    sch = RefreshScheduler(m, lambda: interval["hours"])
    try:
        sch.start()
        first = sch.next_run_time
        assert first is not None and first > datetime.now(timezone.utc)
        assert first.utcoffset() == timedelta(0)
        # First run is one interval from now, not immediately on start.
        assert first <= datetime.now(timezone.utc) + timedelta(hours=6)
        interval["hours"] = 1
        sch.reschedule()
        second = sch.next_run_time
        assert second is not None
        assert second < first
        assert second <= datetime.now(timezone.utc) + timedelta(hours=1)
        assert calls == []
    finally:
        sch.shutdown()
        await asyncio.sleep(0)
    assert sch.next_run_time is None


async def test_next_run_time_none_before_start_and_after_shutdown():
    async def run_fn(trigger):
        return {}

    sch = RefreshScheduler(RefreshManager(run_fn), lambda: 1.0)
    assert sch.next_run_time is None
    try:
        sch.start()
        assert sch.next_run_time is not None
    finally:
        sch.shutdown()
        await asyncio.sleep(0)
    assert sch.next_run_time is None


async def test_scheduled_job_requests_schedule_trigger():
    calls = []

    async def run_fn(trigger):
        calls.append(trigger)
        return {}

    m = RefreshManager(run_fn)
    sch = RefreshScheduler(m, lambda: 6.0)
    try:
        sch.start()
        job = sch._scheduler.get_job("refresh")
        assert job is not None
        assert job.trigger.interval == timedelta(hours=6)
        await job.func(*job.args, **job.kwargs)
        await m.wait_idle()
    finally:
        sch.shutdown()
        await asyncio.sleep(0)
    assert calls == ["schedule"]
