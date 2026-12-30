from __future__ import annotations

import json
import sqlite3
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import get_conn, require_auth
from app.db import M3U_COUNTRY_CODE
from app.models import channel_status
from app.playlist import regenerate_playlist
from app.settings import get_settings
from app.timeutil import now_iso
from app.translator import (
    ensure_dict_translations,
    normalize_name_key,
    refresh_channel_names,
)

router = APIRouter(prefix="/api/channels", dependencies=[Depends(require_auth)])
groups_router = APIRouter(
    prefix="/api/channel-groups", dependencies=[Depends(require_auth)]
)

_VALID_STATUSES = frozenset({"ok", "failed", "unknown", "disabled"})
_VALID_SOURCES = frozenset({"famelack", "m3u"})
_GROUP_EXPR = "COALESCE(NULLIF(TRIM(group_title), ''), '其它')"
_CHANNEL_COLUMNS = (
    "id, nanoid, country, name_en, name_zh, name_zh_manual, translation_source, "
    "languages, is_geo_blocked, disabled, source, group_title"
)
_STREAM_COLUMNS = (
    "s.id, s.url, s.disabled, s.status, s.consecutive_failures, s.ever_ok, "
    "s.last_checked_at, s.last_ok_at, s.latency_ms, s.last_error"
)
_STREAM_CHUNK_SIZE = 500


class ChannelPatch(BaseModel):
    name_zh: str | None = None
    apply_to_same_name: bool = False
    disabled: bool | None = None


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


def _streams_for_channel(conn: sqlite3.Connection, channel_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {_STREAM_COLUMNS} "
        "FROM channel_streams cs JOIN streams s ON s.id = cs.stream_id "
        "WHERE cs.channel_id = ? GROUP BY cs.channel_id, s.id ORDER BY s.id ASC",
        (channel_id,),
    ).fetchall()
    return [_stream_payload(row) for row in rows]


def _streams_for_channels(
    conn: sqlite3.Connection, channel_ids: list[int]
) -> dict[int, list[dict[str, Any]]]:
    grouped: dict[int, list[dict[str, Any]]] = {channel_id: [] for channel_id in channel_ids}
    for start in range(0, len(channel_ids), _STREAM_CHUNK_SIZE):
        chunk = channel_ids[start : start + _STREAM_CHUNK_SIZE]
        placeholders = ",".join("?" for _ in chunk)
        rows = conn.execute(
            f"SELECT cs.channel_id, {_STREAM_COLUMNS} "
            "FROM channel_streams cs JOIN streams s ON s.id = cs.stream_id "
            f"WHERE cs.channel_id IN ({placeholders}) "
            "GROUP BY cs.channel_id, s.id ORDER BY s.id ASC",
            chunk,
        ).fetchall()
        for row in rows:
            grouped[row["channel_id"]].append(_stream_payload(row))
    return grouped


def _channel_payload_from_row(
    row: sqlite3.Row, streams: list[dict[str, Any]]
) -> dict[str, Any]:
    try:
        languages = json.loads(row["languages"])
    except (TypeError, ValueError):
        languages = []
    if not isinstance(languages, list):
        languages = []
    disabled = bool(row["disabled"])
    return {
        "id": row["id"],
        "nanoid": row["nanoid"],
        "country": row["country"],
        "name_en": row["name_en"],
        "name_zh": row["name_zh"],
        "name_zh_manual": row["name_zh_manual"],
        "translation_source": row["translation_source"],
        "languages": languages,
        "is_geo_blocked": bool(row["is_geo_blocked"]),
        "disabled": disabled,
        "source": row["source"],
        "group_title": row["group_title"],
        "status": channel_status(disabled, streams),
        "streams": streams,
    }


def _channel_payload(conn: sqlite3.Connection, channel_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {_CHANNEL_COLUMNS} FROM channels WHERE id = ? AND removed_at IS NULL",
        (channel_id,),
    ).fetchone()
    if row is None:
        return None
    streams = _streams_for_channel(conn, channel_id)
    return _channel_payload_from_row(row, streams)


@router.get("")
async def list_channels(
    country: str | None = None,
    status: str | None = None,
    q: str | None = None,
    geo_blocked: bool | None = None,
    source: str | None = None,
    group: str | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    if status is not None and status not in _VALID_STATUSES:
        raise HTTPException(status_code=400, detail="invalid status")
    if source is not None and source not in _VALID_SOURCES:
        raise HTTPException(status_code=400, detail="invalid source")
    if country is not None and country.lower() == M3U_COUNTRY_CODE:
        return []

    sql = f"SELECT {_CHANNEL_COLUMNS} FROM channels WHERE removed_at IS NULL"
    params: list[object] = []
    if country is not None:
        sql += " AND lower(country) = ?"
        params.append(country.lower())
    if source is not None:
        sql += " AND source = ?"
        params.append(source)
    if group is not None:
        sql += f" AND source = 'm3u' AND {_GROUP_EXPR} = ?"
        params.append(group)
    if geo_blocked is not None:
        sql += " AND is_geo_blocked = ?"
        params.append(1 if geo_blocked else 0)
    sql += " ORDER BY name_en COLLATE NOCASE, id ASC"
    rows = conn.execute(sql, params).fetchall()

    needle = q.lower() if q else None
    if needle is not None:
        rows = [
            row
            for row in rows
            if any(
                needle in (name or "").lower()
                for name in (row["name_en"], row["name_zh"], row["name_zh_manual"])
            )
        ]
    streams_by_channel = _streams_for_channels(conn, [row["id"] for row in rows])
    result: list[dict[str, Any]] = []
    for row in rows:
        payload = _channel_payload_from_row(row, streams_by_channel[row["id"]])
        if status is not None and payload["status"] != status:
            continue
        result.append(payload)
    return result


@router.patch("/{channel_id}")
async def patch_channel(
    channel_id: int,
    body: ChannelPatch,
    request: Request,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, name_en FROM channels WHERE id = ? AND removed_at IS NULL",
        (channel_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="channel not found")

    provided = body.model_fields_set
    if "name_zh" not in provided and "disabled" not in provided:
        raise HTTPException(status_code=400, detail="no fields to update")

    if "name_zh" in provided:
        stripped = (body.name_zh or "").strip()
        name_key = normalize_name_key(row["name_en"])
        if stripped:
            if body.apply_to_same_name:
                conn.execute(
                    "INSERT INTO translations(name_key, name_en, name_zh, source, "
                    "updated_at, fail_count, last_attempt_at) "
                    "VALUES (?, ?, ?, 'manual', ?, 0, NULL) "
                    "ON CONFLICT(name_key) DO UPDATE SET "
                    "name_en = excluded.name_en, name_zh = excluded.name_zh, "
                    "source = 'manual', updated_at = excluded.updated_at, "
                    "fail_count = 0, last_attempt_at = NULL",
                    (name_key, row["name_en"], stripped, now_iso()),
                )
                conn.execute(
                    "UPDATE channels SET name_zh_manual = NULL WHERE id = ?",
                    (channel_id,),
                )
                refresh_channel_names(conn)
            else:
                conn.execute(
                    "UPDATE channels SET name_zh_manual = ? WHERE id = ?",
                    (stripped, channel_id),
                )
                refresh_channel_names(conn, channel_id=channel_id)
        else:
            if body.apply_to_same_name:
                conn.execute(
                    "DELETE FROM translations WHERE name_key = ? AND source = 'manual'",
                    (name_key,),
                )
            conn.execute(
                "UPDATE channels SET name_zh_manual = NULL WHERE id = ?",
                (channel_id,),
            )
            ensure_dict_translations(conn)
            refresh_channel_names(conn)

    if "disabled" in provided and body.disabled is not None:
        conn.execute(
            "UPDATE channels SET disabled = ? WHERE id = ?",
            (1 if body.disabled else 0, channel_id),
        )

    conn.commit()
    regenerate_playlist(
        conn, get_settings(conn), request.app.state.config.data_dir
    )
    payload = _channel_payload(conn, channel_id)
    assert payload is not None
    return payload


@groups_router.get("")
async def list_channel_groups(
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {_GROUP_EXPR} AS title, COUNT(*) AS channel_count FROM channels "
        "WHERE source = 'm3u' AND removed_at IS NULL AND disabled = 0 "
        f"GROUP BY {_GROUP_EXPR} ORDER BY title ASC"
    ).fetchall()
    return [
        {"title": row["title"], "channel_count": row["channel_count"]} for row in rows
    ]
