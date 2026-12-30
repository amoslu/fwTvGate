from __future__ import annotations

import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import get_conn, require_auth
from app.db import M3U_COUNTRY_CODE

router = APIRouter(prefix="/api/countries", dependencies=[Depends(require_auth)])


class CountriesPayload(BaseModel):
    enabled: list[str]


def _list_countries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT code, name_en, name_zh, channel_count, enabled, last_fetched_at, fetch_status "
        "FROM countries WHERE code != ? ORDER BY code ASC",
        (M3U_COUNTRY_CODE,),
    ).fetchall()
    return [
        {
            "code": row["code"],
            "name_en": row["name_en"],
            "name_zh": row["name_zh"],
            "channel_count": row["channel_count"],
            "enabled": bool(row["enabled"]),
            "last_fetched_at": row["last_fetched_at"],
            "fetch_status": row["fetch_status"],
        }
        for row in rows
    ]


@router.get("")
async def list_countries(
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    return _list_countries(conn)


@router.put("")
async def set_countries(
    payload: CountriesPayload,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    enabled = sorted({code.lower() for code in payload.enabled})
    existing = {
        row["code"]
        for row in conn.execute(
            "SELECT code FROM countries WHERE code != ?", (M3U_COUNTRY_CODE,)
        )
    }
    unknown = [code for code in enabled if code not in existing]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"unknown country code(s): {', '.join(unknown)}",
        )

    if enabled:
        placeholders = ", ".join("?" for _ in enabled)
        conn.execute(
            "UPDATE countries SET enabled = CASE WHEN code IN "
            f"({placeholders}) THEN 1 ELSE 0 END",
            enabled,
        )
    else:
        conn.execute("UPDATE countries SET enabled = 0")
    conn.commit()

    manager = getattr(request.app.state, "manager", None)
    if manager:
        manager.request("config")
    return _list_countries(conn)
