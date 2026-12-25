from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Response

from app.api.deps import get_conn
from app.playlist import build_playlist
from app.settings import get_settings

router = APIRouter()

_MEDIA_TYPE = "application/x-mpegURL; charset=utf-8"


def _render(conn: sqlite3.Connection, country_code: str | None) -> Response:
    settings = get_settings(conn)
    content = build_playlist(
        conn,
        country_code=country_code,
        exclude_geo_blocked=settings.exclude_geo_blocked,
        output_all_streams=settings.output_all_streams,
    )
    if content is None:
        raise HTTPException(status_code=404, detail="country not found")
    return Response(
        content=content,
        media_type=_MEDIA_TYPE,
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/playlist.m3u")
async def full_playlist(conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    return _render(conn, None)


@router.get("/playlist/{cc}.m3u")
async def country_playlist(
    cc: str, conn: sqlite3.Connection = Depends(get_conn)
) -> Response:
    return _render(conn, cc.lower())
