import asyncio

from app.pipeline import RefreshManager
from app.timeutil import parse_iso


async def test_second_request_while_running_is_queued_and_coalesced():
    gate = asyncio.Event()
    started = []

    async def run_fn(trigger):
        started.append(trigger)
        if trigger == "manual":
            await gate.wait()
        return {"status": "success"}

    m = RefreshManager(run_fn)
    assert m.request("manual") == "started"
    assert m.running is True and m.current_trigger == "manual" and m.current_started_at
    parse_iso(m.current_started_at)
    assert m.request("config") == "queued"
    assert m.request("config") == "queued"
    gate.set()
    await m.wait_idle()
    assert started == ["manual", "queued"]
    assert m.running is False and m.pending is False and m.current_trigger is None
    assert m.current_started_at is None


async def test_run_fn_exception_does_not_wedge_manager():
    calls = []

    async def run_fn(trigger):
        calls.append(trigger)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return {"status": "success"}

    m = RefreshManager(run_fn)
    assert m.request("startup") == "started"
    await m.wait_idle()
    assert m.running is False
    assert m.current_trigger is None and m.current_started_at is None
    assert m.request("manual") == "started"
    await m.wait_idle()
    assert calls == ["startup", "manual"]


async def test_queued_run_still_happens_after_failing_run():
    calls = []
    gate = asyncio.Event()

    async def run_fn(trigger):
        calls.append(trigger)
        if trigger == "startup":
            await gate.wait()
            raise RuntimeError("boom")
        return {"status": "success"}

    m = RefreshManager(run_fn)
    assert m.request("startup") == "started"
    assert m.request("manual") == "queued"
    gate.set()
    await m.wait_idle()
    assert calls == ["startup", "queued"]
    assert m.running is False and m.pending is False and m.current_trigger is None


async def test_pending_reflects_queued_request_while_running():
    gate = asyncio.Event()
    entered = asyncio.Event()
    started = []

    async def run_fn(trigger):
        started.append(trigger)
        entered.set()
        await gate.wait()
        return {}

    m = RefreshManager(run_fn)
    assert m.request("manual") == "started"
    assert m.pending is False
    try:
        await entered.wait()
        assert m.running is True
        assert m.request("config") == "queued"
        assert m.pending is True
        assert m.request("config") == "queued"
        assert m.pending is True
    finally:
        gate.set()
        await m.wait_idle()
    assert m.pending is False
    assert m.running is False
    assert started == ["manual", "queued"]
