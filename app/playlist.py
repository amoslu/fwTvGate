from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from app.settings import Settings

_HEADER = "#EXTM3U"


def _clean(value: str) -> str:
    return value.replace("\r", " ").replace("\n", " ").replace('"', "'")


def _first_language(raw: str) -> str | None:
    try:
        languages = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(languages, list):
        return None
    for lang in languages:
        if isinstance(lang, str) and lang:
            return lang
    return None


def _countries(conn: sqlite3.Connection, country_code: str | None) -> list[sqlite3.Row] | None:
    if country_code is not None:
        row = conn.execute(
            "SELECT code, name_en, name_zh FROM countries WHERE code = ? AND enabled = 1",
            (country_code,),
        ).fetchone()
        return None if row is None else [row]
    return conn.execute(
        "SELECT code, name_en, name_zh FROM countries WHERE enabled = 1 ORDER BY code ASC"
    ).fetchall()


_GROUP_EXPR = "COALESCE(NULLIF(TRIM(group_title), ''), '其它')"


def _channels(conn: sqlite3.Connection, code: str, *, exclude_geo_blocked: bool) -> list[sqlite3.Row]:
    sql = (
        "SELECT id, nanoid, name_en, name_zh, languages FROM channels "
        "WHERE country = ? AND source = 'famelack' AND removed_at IS NULL AND disabled = 0"
    )
    if exclude_geo_blocked:
        sql += " AND is_geo_blocked = 0"
    sql += " ORDER BY name_en COLLATE NOCASE, id ASC"
    return conn.execute(sql, (code,)).fetchall()


def _m3u_groups(conn: sqlite3.Connection, *, exclude_geo_blocked: bool) -> list[str]:
    sql = (
        f"SELECT {_GROUP_EXPR} AS group_title FROM channels "
        "WHERE source = 'm3u' AND removed_at IS NULL AND disabled = 0"
    )
    if exclude_geo_blocked:
        sql += " AND is_geo_blocked = 0"
    sql += f" GROUP BY {_GROUP_EXPR} ORDER BY {_GROUP_EXPR} ASC"
    return [row["group_title"] for row in conn.execute(sql)]


def _m3u_channels(
    conn: sqlite3.Connection, group_title: str, *, exclude_geo_blocked: bool
) -> list[sqlite3.Row]:
    sql = (
        "SELECT id, nanoid, name_en, name_zh, languages FROM channels "
        f"WHERE source = 'm3u' AND removed_at IS NULL AND disabled = 0 AND {_GROUP_EXPR} = ?"
    )
    if exclude_geo_blocked:
        sql += " AND is_geo_blocked = 0"
    sql += " ORDER BY name_en COLLATE NOCASE, id ASC"
    return conn.execute(sql, (group_title,)).fetchall()


def _stream_urls(conn: sqlite3.Connection, channel_id: int, *, all_streams: bool) -> list[str]:
    sql = (
        "SELECT s.url FROM streams s "
        "WHERE s.id IN (SELECT DISTINCT cs.stream_id FROM channel_streams cs WHERE cs.channel_id = ?) "
        "AND s.disabled = 0 AND s.ever_ok = 1 AND s.status = 'ok' "
        "ORDER BY s.latency_ms IS NULL, s.latency_ms ASC, s.last_ok_at DESC, s.id ASC"
    )
    if not all_streams:
        sql += " LIMIT 1"
    return [row["url"] for row in conn.execute(sql, (channel_id,))]


def _render_group(
    conn: sqlite3.Connection,
    lines: list[str],
    channels: list[sqlite3.Row],
    group_title: str,
    *,
    output_all_streams: bool,
) -> None:
    for channel in channels:
        urls = _stream_urls(conn, channel["id"], all_streams=output_all_streams)
        if not urls:
            continue
        name = _clean(channel["name_zh"])
        parts = [
            "-1",
            f'tvg-id="{_clean(channel["nanoid"])}"',
            f'tvg-name="{name}"',
        ]
        lang = _first_language(channel["languages"])
        if lang:
            parts.append(f'tvg-language="{_clean(lang)}"')
        parts.append(f'group-title="{_clean(group_title)}"')
        extinf = f'#EXTINF:{" ".join(parts)},{name}'
        for url in urls:
            lines.append(extinf)
            lines.append(url)


def build_playlist(
    conn: sqlite3.Connection,
    *,
    country_code: str | None,
    exclude_geo_blocked: bool,
    output_all_streams: bool,
) -> str | None:
    countries = _countries(conn, country_code)
    if countries is None:
        return None

    lines = [_HEADER]
    for country in countries:
        country_zh = (country["name_zh"] or "").strip() or country["name_en"]
        channels = _channels(conn, country["code"], exclude_geo_blocked=exclude_geo_blocked)
        _render_group(conn, lines, channels, country_zh, output_all_streams=output_all_streams)
    if country_code is None:
        for group_title in _m3u_groups(conn, exclude_geo_blocked=exclude_geo_blocked):
            channels = _m3u_channels(conn, group_title, exclude_geo_blocked=exclude_geo_blocked)
            _render_group(conn, lines, channels, group_title, output_all_streams=output_all_streams)
    return "\n".join(lines) + "\n"


def write_playlist_file(path: Path, content: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / (path.name + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def regenerate_playlist(conn: sqlite3.Connection, settings: Settings, data_dir: Path) -> str:
    content = build_playlist(
        conn,
        country_code=None,
        exclude_geo_blocked=settings.exclude_geo_blocked,
        output_all_streams=settings.output_all_streams,
    )
    assert content is not None
    write_playlist_file(Path(data_dir) / "playlist.m3u", content)
    return content
