from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx

from app.timeutil import now_iso, parse_iso, to_iso, utcnow

_STREAM_COLUMNS = (
    "id, url, disabled, status, consecutive_failures, ever_ok, "
    "last_checked_at, last_ok_at, latency_ms, last_error"
)


@dataclass(frozen=True)
class ProbeResult:
    ok: bool
    latency_ms: int | None
    error: str | None
    checked_at: str


async def probe_url(
    url: str,
    client: httpx.AsyncClient,
    *,
    timeout: float,
    user_agent: str,
    max_bytes: int = 4096,
) -> ProbeResult:
    started = time.perf_counter()
    try:
        async with client.stream(
            "GET",
            url,
            timeout=timeout,
            headers={"User-Agent": user_agent},
            follow_redirects=True,
        ) as response:
            if not 200 <= response.status_code < 300:
                return ProbeResult(False, None, f"http {response.status_code}", now_iso())
            buf = bytearray()
            async for chunk in response.aiter_bytes():
                buf.extend(chunk)
                if len(buf) >= max_bytes:
                    break
            body = bytes(buf[:max_bytes]).decode("utf-8", errors="ignore")
    except (httpx.TimeoutException, TimeoutError):
        return ProbeResult(False, None, "timeout", now_iso())
    except httpx.HTTPError:
        return ProbeResult(False, None, "network error", now_iso())
    except httpx.InvalidURL:
        return ProbeResult(False, None, "invalid url", now_iso())

    if "#extm3u" not in body.lower():
        return ProbeResult(False, None, "not m3u8", now_iso())
    latency_ms = int((time.perf_counter() - started) * 1000)
    return ProbeResult(True, latency_ms, None, now_iso())


def apply_probe_result(
    stream: Mapping[str, Any],
    result: ProbeResult,
    *,
    threshold: int,
) -> dict[str, Any]:
    if result.ok:
        return {
            "status": "ok",
            "consecutive_failures": 0,
            "ever_ok": 1,
            "last_checked_at": result.checked_at,
            "last_ok_at": result.checked_at,
            "latency_ms": result.latency_ms,
            "last_error": None,
        }
    failures = (stream.get("consecutive_failures") or 0) + 1
    return {
        "status": "failed" if failures >= threshold else stream["status"],
        "consecutive_failures": failures,
        "ever_ok": stream.get("ever_ok") or 0,
        "last_checked_at": result.checked_at,
        "last_ok_at": stream.get("last_ok_at"),
        "latency_ms": None,
        "last_error": result.error,
    }


def select_stream_ids_for_probe(
    conn: sqlite3.Connection,
    *,
    ttl_hours: float,
    now: str | None = None,
) -> list[int]:
    now_dt = parse_iso(now) if now is not None else utcnow()
    cutoff = to_iso(now_dt - timedelta(hours=ttl_hours))
    rows = conn.execute(
        """
        SELECT DISTINCT s.id
        FROM streams s
        JOIN channel_streams cs ON cs.stream_id = s.id
        JOIN channels c ON c.id = cs.channel_id
        JOIN countries co ON co.code = c.country
        WHERE s.disabled = 0
          AND c.removed_at IS NULL
          AND (c.source = 'm3u' OR co.enabled = 1)
          AND (s.last_checked_at IS NULL OR s.last_checked_at < ?)
        ORDER BY s.id
        """,
        (cutoff,),
    ).fetchall()
    return [row[0] for row in rows]


async def probe_one(
    conn: sqlite3.Connection,
    stream_id: int,
    client: httpx.AsyncClient,
    *,
    timeout: float,
    user_agent: str,
    threshold: int,
) -> dict[str, Any] | None:
    row = conn.execute(f"SELECT {_STREAM_COLUMNS} FROM streams WHERE id = ?", (stream_id,)).fetchone()
    if row is None:
        return None
    stream = dict(row)
    result = await probe_url(stream["url"], client, timeout=timeout, user_agent=user_agent)
    updates = apply_probe_result(stream, result, threshold=threshold)
    conn.execute(
        "UPDATE streams SET status = ?, consecutive_failures = ?, ever_ok = ?, "
        "last_checked_at = ?, last_ok_at = ?, latency_ms = ?, last_error = ? WHERE id = ?",
        (
            updates["status"],
            updates["consecutive_failures"],
            updates["ever_ok"],
            updates["last_checked_at"],
            updates["last_ok_at"],
            updates["latency_ms"],
            updates["last_error"],
            stream_id,
        ),
    )
    conn.commit()
    return {**stream, **updates}


async def probe_and_record(
    conn: sqlite3.Connection,
    stream_ids: Sequence[int],
    client: httpx.AsyncClient,
    *,
    timeout: float,
    user_agent: str,
    concurrency: int,
    threshold: int,
) -> dict[str, int]:
    semaphore = asyncio.Semaphore(concurrency)

    async def run(stream_id: int) -> dict[str, Any] | None:
        async with semaphore:
            return await probe_one(
                conn,
                stream_id,
                client,
                timeout=timeout,
                user_agent=user_agent,
                threshold=threshold,
            )

    rows = await asyncio.gather(*(run(stream_id) for stream_id in stream_ids))
    conn.commit()
    results = [row for row in rows if row is not None]
    # 成功探测会写 last_error=None；失败（即使未达阈值）写非空错误，据此统计本轮探测结果
    ok = sum(1 for row in results if row["last_error"] is None)
    return {"checked": len(results), "ok": ok, "failed": len(results) - ok}
