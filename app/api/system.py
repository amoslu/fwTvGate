from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request

from app.api.deps import get_conn, require_auth
from app.settings import get_settings, put_settings
from app.timeutil import to_iso

router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

_RUN_COLUMNS = "id, trigger, started_at, finished_at, status, summary, error"


def _parse_summary(raw: str | None) -> dict[str, Any] | None:
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "trigger": row["trigger"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "status": row["status"],
        "summary": _parse_summary(row["summary"]),
        "error": row["error"],
    }


def _settings_payload(request: Request, conn: sqlite3.Connection) -> dict[str, Any]:
    return {
        **asdict(get_settings(conn)),
        "llm_configured": bool(request.app.state.llm_configured),
    }


@router.post("/refresh")
async def trigger_refresh(request: Request) -> dict[str, str]:
    manager = request.app.state.manager
    if manager.running:
        raise HTTPException(status_code=409, detail="refresh already running")
    manager.request("manual")
    return {"status": "started"}


@router.get("/status")
async def get_status(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    manager = request.app.state.manager
    scheduler = request.app.state.scheduler
    next_run_time = scheduler.next_run_time if scheduler is not None else None
    row = conn.execute(
        f"SELECT {_RUN_COLUMNS} FROM refresh_runs ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return {
        "running": bool(manager.running),
        "pending": bool(manager.pending),
        "current_trigger": manager.current_trigger,
        "current_started_at": manager.current_started_at,
        "next_run_at": to_iso(next_run_time) if next_run_time is not None else None,
        "last_run": _row_to_run(row) if row is not None else None,
    }


@router.get("/runs")
async def list_runs(
    limit: int = Query(default=20, ge=1, le=200),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {_RUN_COLUMNS} FROM refresh_runs ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [_row_to_run(row) for row in rows]


@router.get("/settings")
async def get_settings_endpoint(
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    return _settings_payload(request, conn)


@router.put("/settings")
async def update_settings(
    request: Request,
    body: dict[str, Any] = Body(...),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    try:
        put_settings(conn, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    scheduler = request.app.state.scheduler
    if scheduler is not None and "refresh_interval_hours" in body:
        scheduler.reschedule()
    request.app.state.manager.request("config")
    return _settings_payload(request, conn)
