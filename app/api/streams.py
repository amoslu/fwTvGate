from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import get_conn, require_auth
from app.playlist import regenerate_playlist
from app.prober import probe_one
from app.settings import get_settings

router = APIRouter(prefix="/api/streams", dependencies=[Depends(require_auth)])

_STREAM_COLUMNS = (
    "id, url, disabled, status, consecutive_failures, ever_ok, "
    "last_checked_at, last_ok_at, latency_ms, last_error"
)


class StreamPatch(BaseModel):
    disabled: bool


def _stream_payload(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "url": row["url"],
        "disabled": bool(row["disabled"]),
        "status": row["status"],
        "consecutive_failures": row["consecutive_failures"],
        "ever_ok": bool(row["ever_ok"]),
        "last_checked_at": row["last_checked_at"],
        "last_ok_at": row["last_ok_at"],
        "latency_ms": row["latency_ms"],
        "last_error": row["last_error"],
    }


def _get_stream(conn: sqlite3.Connection, stream_id: int) -> sqlite3.Row:
    row = conn.execute(
        f"SELECT {_STREAM_COLUMNS} FROM streams WHERE id = ?", (stream_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="stream not found")
    return row


@router.patch("/{stream_id}")
async def patch_stream(
    stream_id: int,
    body: StreamPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    _get_stream(conn, stream_id)
    conn.execute(
        "UPDATE streams SET disabled = ? WHERE id = ?",
        (1 if body.disabled else 0, stream_id),
    )
    conn.commit()
    regenerate_playlist(
        conn, get_settings(conn), request.app.state.config.data_dir
    )
    return _stream_payload(_get_stream(conn, stream_id))


@router.post("/{stream_id}/probe")
async def probe_stream(
    stream_id: int,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    _get_stream(conn, stream_id)
    settings = get_settings(conn)
    row = await probe_one(
        conn,
        stream_id,
        request.app.state.probe_client,
        timeout=settings.probe_timeout_seconds,
        user_agent=settings.user_agent,
        threshold=settings.failure_threshold,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="stream not found")
    regenerate_playlist(conn, settings, request.app.state.config.data_dir)
    return _stream_payload(_get_stream(conn, stream_id))
