import asyncio

import httpx
import pytest

from app.prober import (
    ProbeResult,
    apply_probe_result,
    probe_and_record,
    probe_one,
    probe_url,
    select_stream_ids_for_probe,
)
from app.timeutil import now_iso
from tests.helpers import insert_channel, insert_country, insert_stream

_CLIENTS: list[httpx.AsyncClient] = []


@pytest.fixture(autouse=True)
async def _close_clients():
    yield
    for client in _CLIENTS:
        await client.aclose()
    _CLIENTS.clear()


def make_client(handler) -> httpx.AsyncClient:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    _CLIENTS.append(client)
    return client


class _ChunkStream(httpx.AsyncByteStream):
    def __init__(self, chunks):
        self.chunks = list(chunks)
        self.yielded_chunks = 0
        self.yielded_bytes = 0

    async def __aiter__(self):
        for chunk in self.chunks:
            self.yielded_chunks += 1
            self.yielded_bytes += len(chunk)
            yield chunk


class _TimeoutAfterFirstChunk(httpx.AsyncByteStream):
    async def __aiter__(self):
        yield b"#EXTM3U\n"
        raise httpx.ReadTimeout("read timed out")


async def test_probe_url_ok_and_html_and_404_and_timeout():
    def handler(req):
        if req.url.path == "/ok":
            return httpx.Response(200, text="#EXTM3U\n")
        if req.url.path == "/html":
            return httpx.Response(200, text="<html>")
        if req.url.path == "/404":
            return httpx.Response(404)
        if req.url.path == "/slow":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(500)

    client = make_client(handler)

    r = await probe_url("http://x/ok", client, timeout=1, user_agent="ua")
    assert r.ok and r.error is None and r.latency_ms is not None and r.checked_at.endswith("+00:00")
    assert isinstance(r.latency_ms, int) and r.latency_ms >= 0

    r_html = await probe_url("http://x/html", client, timeout=1, user_agent="ua")
    assert r_html.error == "not m3u8"
    assert r_html.ok is False and r_html.latency_ms is None and r_html.checked_at.endswith("+00:00")

    r_404 = await probe_url("http://x/404", client, timeout=1, user_agent="ua")
    assert r_404.error == "http 404" and r_404.ok is False and r_404.latency_ms is None

    r_slow = await probe_url("http://x/slow", client, timeout=1, user_agent="ua")
    assert r_slow.error == "timeout" and r_slow.ok is False and r_slow.latency_ms is None
    assert r_slow.checked_at.endswith("+00:00")


async def test_probe_url_network_error_and_timeout_during_body():
    def network_handler(req):
        raise httpx.ConnectError("boom")

    client = make_client(network_handler)
    r = await probe_url("http://x/any", client, timeout=1, user_agent="ua")
    assert r.ok is False and r.error == "network error" and r.latency_ms is None

    def body_timeout_handler(req):
        return httpx.Response(200, stream=_TimeoutAfterFirstChunk())

    client2 = make_client(body_timeout_handler)
    r2 = await probe_url("http://x/body-slow", client2, timeout=1, user_agent="ua")
    assert r2.ok is False and r2.error == "timeout" and r2.latency_ms is None


async def test_probe_url_malformed_url_is_normal_failure():
    def handler(req):
        raise AssertionError("malformed URL should not reach transport")

    client = make_client(handler)
    r = await probe_url("http://[bad-ipv6]/x", client, timeout=1, user_agent="ua")
    assert r.ok is False and r.error == "invalid url" and r.latency_ms is None
    assert r.checked_at.endswith("+00:00")


async def test_probe_url_caps_body_read_at_max_bytes():
    # 只读前 4096 字节即断开；首块合法即成功，后续大块不应被读完
    large = _ChunkStream([b"#EXTM3U\n"] + [b"x" * 1023] * 20)

    def handler(req):
        return httpx.Response(200, stream=large)

    client = make_client(handler)
    r = await probe_url("http://x/large", client, timeout=1, user_agent="ua")
    assert r.ok and r.error is None
    assert large.yielded_bytes < 8 + 1023 * 20
    assert large.yielded_bytes <= 4096 + 1023

    # 大小写不敏感 + 非法 UTF-8 忽略
    def mixed_handler(req):
        return httpx.Response(200, content=b"\xff\xfe#extm3u\n")

    client2 = make_client(mixed_handler)
    assert (await probe_url("http://x/mixed", client2, timeout=1, user_agent="ua")).ok

    # #EXTM3U（7 字节）恰好在第 4096 字节结束 → 命中；再后移 1 字节 → 未命中
    def boundary_handler(req):
        if req.url.path == "/inside":
            return httpx.Response(200, content=b"x" * 4089 + b"#EXTM3U")
        return httpx.Response(200, content=b"x" * 4090 + b"#EXTM3U")

    client3 = make_client(boundary_handler)
    assert (await probe_url("http://x/inside", client3, timeout=1, user_agent="ua")).ok
    r_beyond = await probe_url("http://x/beyond", client3, timeout=1, user_agent="ua")
    assert r_beyond.ok is False and r_beyond.error == "not m3u8"


async def test_probe_url_follows_redirect_and_checks_header():
    calls = []

    def handler(req):
        calls.append((str(req.url), req.headers.get("user-agent")))
        if req.url.path == "/redir":
            return httpx.Response(302, headers={"Location": "/ok"})
        if req.url.path == "/ok":
            return httpx.Response(200, text="#EXTM3U\n")
        return httpx.Response(404)

    client = make_client(handler)
    r = await probe_url("http://x/redir", client, timeout=1, user_agent="ua-test")
    assert r.ok and r.error is None and r.latency_ms is not None
    assert [url for url, _ in calls] == ["http://x/redir", "http://x/ok"]
    assert all(ua == "ua-test" for _, ua in calls)


def test_apply_probe_result_fail_threshold_state_machine():
    keys = {
        "status",
        "consecutive_failures",
        "ever_ok",
        "last_checked_at",
        "last_ok_at",
        "latency_ms",
        "last_error",
    }
    base = {"status": "unknown", "consecutive_failures": 0, "ever_ok": 0, "last_ok_at": None}
    fail = ProbeResult(False, None, "timeout", "T1")
    u1 = apply_probe_result(base, fail, threshold=3)
    assert set(u1) == keys
    assert u1["status"] == "unknown" and u1["consecutive_failures"] == 1
    assert u1["last_checked_at"] == "T1" and u1["last_error"] == "timeout"
    assert u1["ever_ok"] == 0 and u1["last_ok_at"] is None and u1["latency_ms"] is None

    u2 = apply_probe_result({**base, **u1}, fail, threshold=3)
    assert u2["status"] == "unknown" and u2["consecutive_failures"] == 2
    u3 = apply_probe_result({**base, **u2}, fail, threshold=3)
    assert u3["status"] == "failed" and u3["consecutive_failures"] == 3
    assert u3["ever_ok"] == 0 and u3["last_ok_at"] is None

    ok = ProbeResult(True, 50, None, "T4")
    u4 = apply_probe_result({**base, **u3}, ok, threshold=3)
    assert set(u4) == keys
    assert (u4["status"], u4["ever_ok"], u4["consecutive_failures"], u4["latency_ms"]) == ("ok", 1, 0, 50)
    assert u4["last_checked_at"] == "T4" and u4["last_ok_at"] == "T4" and u4["last_error"] is None

    # 曾是 ok 的流失败 1 次仍是 ok
    once = apply_probe_result(
        {"status": "ok", "consecutive_failures": 0, "ever_ok": 1, "last_ok_at": "T0"}, fail, threshold=3
    )
    assert once["status"] == "ok" and once["last_ok_at"] == "T0" and once["ever_ok"] == 1
    assert once["consecutive_failures"] == 1 and once["latency_ms"] is None
    assert once["last_checked_at"] == "T1" and once["last_error"] == "timeout"


def test_select_stream_ids_ttl_boundary_and_filters(conn):
    now = "2026-01-01T06:00:00+00:00"
    cutoff = "2026-01-01T00:00:00+00:00"

    ch_live = insert_channel(conn, nanoid="live", country="cn", name_en="Live")
    ch_removed = insert_channel(
        conn, nanoid="removed", country="cn", name_en="Removed", removed_at="2026-01-01T00:00:00+00:00"
    )
    insert_country(conn, "us", name_en="United States", enabled=0)
    ch_disabled_country = insert_channel(conn, nanoid="us1", country="us", name_en="US")

    due = insert_stream(conn, "http://x/due", channel_id=ch_live)
    fresh = insert_stream(conn, "http://x/fresh", channel_id=ch_live, last_checked_at=cutoff)
    stale = insert_stream(
        conn, "http://x/stale", channel_id=ch_live, last_checked_at="2025-12-31T23:59:59+00:00"
    )
    insert_stream(conn, "http://x/removed", channel_id=ch_removed)
    insert_stream(conn, "http://x/us", channel_id=ch_disabled_country)
    insert_stream(conn, "http://x/disabled", channel_id=ch_live, disabled=1)
    insert_stream(
        conn,
        "http://x/stale-removed",
        channel_id=ch_removed,
        last_checked_at="2025-01-01T00:00:00+00:00",
    )
    # 同时挂在已删除频道与正常频道上 → 仍应被选中
    shared_live = insert_stream(conn, "http://x/shared", channel_id=ch_removed)
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id) VALUES (?,?)", (ch_live, shared_live))
    conn.commit()

    ids = select_stream_ids_for_probe(conn, ttl_hours=6, now=now)
    assert ids == [due, stale, shared_live]

    # 时间前进 1 秒后 fresh（恰好等于旧 cutoff）也到期
    ids_later = select_stream_ids_for_probe(conn, ttl_hours=6, now="2026-01-01T06:00:01+00:00")
    assert ids_later == [due, fresh, stale, shared_live]


def test_select_includes_m3u_channel_even_though_sentinel_country_disabled(conn):
    insert_country(conn, "m3u", name_en="M3U", name_zh="M3U", enabled=0)
    insert_country(conn, "us", name_en="US", name_zh="美国", enabled=0)
    m3u_ch = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="台", source="m3u",
                            canonical_key="台", group_title="央视频道")
    us_ch = insert_channel(conn, nanoid="u1", country="us", name_en="US TV", source="famelack")
    s1 = insert_stream(conn, "http://m3u/1.m3u8", channel_id=m3u_ch)
    s2 = insert_stream(conn, "http://us/1.m3u8", channel_id=us_ch)
    assert select_stream_ids_for_probe(conn, ttl_hours=6, now="2026-01-01T06:00:00+00:00") == [s1]
    assert s2 not in select_stream_ids_for_probe(conn, ttl_hours=6, now="2026-01-01T06:00:00+00:00")


async def test_probe_and_record_updates_db(conn):
    ch1 = insert_channel(conn, nanoid="a1", country="cn", name_en="Alpha")
    ch2 = insert_channel(conn, nanoid="a2", country="cn", name_en="Beta")
    ch3 = insert_channel(conn, nanoid="a3", country="hk", name_en="Gamma")
    shared = insert_stream(conn, "http://x/ok", channel_id=ch1)
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id) VALUES (?,?)", (ch2, shared))
    conn.commit()
    bad = insert_stream(conn, "http://x/bad", channel_id=ch3)

    calls = []

    def handler(req):
        calls.append(str(req.url))
        if req.url.path == "/ok":
            return httpx.Response(200, text="#EXTM3U\n")
        if req.url.path == "/bad":
            return httpx.Response(500)
        return httpx.Response(404)

    client = make_client(handler)
    out = await probe_and_record(
        conn, [shared, bad], client, timeout=1, user_agent="ua-test", concurrency=4, threshold=1
    )
    assert out == {"checked": 2, "ok": 1, "failed": 1}
    # 共享 URL 只有一个 stream 行 → 只探测一次
    assert calls.count("http://x/ok") == 1
    assert calls.count("http://x/bad") == 1

    row = conn.execute("SELECT * FROM streams WHERE id=?", (shared,)).fetchone()
    assert row["status"] == "ok" and row["ever_ok"] == 1 and row["consecutive_failures"] == 0
    assert row["last_checked_at"].endswith("+00:00")
    assert row["last_ok_at"] == row["last_checked_at"]
    assert row["latency_ms"] is not None and row["last_error"] is None

    # 两个频道读到的共享流状态一致
    rows = conn.execute(
        "SELECT cs.channel_id, s.id, s.status, s.ever_ok FROM channel_streams cs "
        "JOIN streams s ON s.id = cs.stream_id WHERE cs.channel_id IN (?,?) ORDER BY cs.channel_id",
        (ch1, ch2),
    ).fetchall()
    assert [tuple(r) for r in rows] == [(ch1, shared, "ok", 1), (ch2, shared, "ok", 1)]

    bad_row = conn.execute("SELECT * FROM streams WHERE id=?", (bad,)).fetchone()
    assert bad_row["status"] == "failed" and bad_row["ever_ok"] == 0
    assert bad_row["consecutive_failures"] == 1 and bad_row["latency_ms"] is None
    assert bad_row["last_ok_at"] is None and bad_row["last_error"] == "http 500"
    assert bad_row["last_checked_at"].endswith("+00:00")

    # 刚探测过，TTL 内不再选中
    assert select_stream_ids_for_probe(conn, ttl_hours=6, now=now_iso()) == []


async def test_probe_one_missing_threshold_and_recovery(conn):
    state = {"status": 500}

    def handler(req):
        if state["status"] == 200:
            return httpx.Response(200, text="#extm3u\n")
        return httpx.Response(state["status"])

    client = make_client(handler)
    assert await probe_one(conn, 9999, client, timeout=1, user_agent="ua", threshold=3) is None

    ch = insert_channel(conn, nanoid="p1", country="cn", name_en="Probe")
    sid = insert_stream(conn, "http://x/s", channel_id=ch)

    r1 = await probe_one(conn, sid, client, timeout=1, user_agent="ua", threshold=3)
    assert r1 is not None
    assert set(r1) == {
        "id",
        "url",
        "disabled",
        "status",
        "consecutive_failures",
        "ever_ok",
        "last_checked_at",
        "last_ok_at",
        "latency_ms",
        "last_error",
    }
    assert r1["id"] == sid and r1["url"] == "http://x/s" and r1["disabled"] == 0
    assert r1["status"] == "unknown" and r1["consecutive_failures"] == 1
    assert r1["ever_ok"] == 0 and r1["last_error"] == "http 500" and r1["latency_ms"] is None
    assert r1["last_ok_at"] is None and r1["last_checked_at"].endswith("+00:00")

    persisted = conn.execute(
        "SELECT status, consecutive_failures, last_error FROM streams WHERE id=?", (sid,)
    ).fetchone()
    assert tuple(persisted) == ("unknown", 1, "http 500")

    state["status"] = 200
    r2 = await probe_one(conn, sid, client, timeout=1, user_agent="ua", threshold=3)
    assert r2["status"] == "ok" and r2["consecutive_failures"] == 0 and r2["ever_ok"] == 1
    assert r2["last_error"] is None and r2["last_ok_at"] == r2["last_checked_at"]
    assert isinstance(r2["latency_ms"], int) and r2["last_checked_at"].endswith("+00:00")


async def test_probe_and_record_reports_below_threshold_outcomes(conn):
    ch = insert_channel(conn, nanoid="o1", country="cn", name_en="Outcome")
    sid = insert_stream(conn, "http://x/down", channel_id=ch)

    def handler(req):
        return httpx.Response(503)

    client = make_client(handler)
    out = await probe_and_record(
        conn, [sid], client, timeout=1, user_agent="ua", concurrency=2, threshold=3
    )
    assert out == {"checked": 1, "ok": 0, "failed": 1}
    row = conn.execute("SELECT status, consecutive_failures FROM streams WHERE id=?", (sid,)).fetchone()
    assert tuple(row) == ("unknown", 1)


async def test_probe_and_record_limits_concurrency(conn):
    ch = insert_channel(conn, nanoid="c1", country="cn", name_en="Conc")
    ids = [insert_stream(conn, f"http://x/s{i}", channel_id=ch) for i in range(5)]
    state = {"active": 0, "max_active": 0}

    async def handler(req):
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        try:
            await asyncio.sleep(0.02)
            return httpx.Response(200, text="#EXTM3U\n")
        finally:
            state["active"] -= 1

    client = make_client(handler)
    out = await probe_and_record(
        conn, ids, client, timeout=1, user_agent="ua", concurrency=2, threshold=3
    )
    assert out == {"checked": 5, "ok": 5, "failed": 0}
    assert state["max_active"] == 2
    rows = conn.execute("SELECT status, ever_ok FROM streams ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("ok", 1)] * 5
