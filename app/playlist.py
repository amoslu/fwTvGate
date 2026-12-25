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


def _channels(conn: sqlite3.Connection, code: str, *, exclude_geo_blocked: bool) -> list[sqlite3.Row]:
    sql = (
        "SELECT id, nanoid, name_en, name_zh, languages FROM channels "
        "WHERE country = ? AND removed_at IS NULL AND disabled = 0"
    )
    if exclude_geo_blocked:
        sql += " AND is_geo_blocked = 0"
    sql += " ORDER BY name_en COLLATE NOCASE, id ASC"
    return conn.execute(sql, (code,)).fetchall()


def _stream_urls(conn: sqlite3.Connection, channel_id: int, *, all_streams: bool) -> list[str]:
    sql = (
        "SELECT s.url FROM channel_streams cs JOIN streams s ON s.id = cs.stream_id "
        "WHERE cs.channel_id = ? AND s.disabled = 0 AND s.ever_ok = 1 AND s.status = 'ok' "
        "ORDER BY s.latency_ms IS NULL, s.latency_ms ASC, s.last_ok_at DESC, s.id ASC"
    )
    if not all_streams:
        sql += " LIMIT 1"
    return [row["url"] for row in conn.execute(sql, (channel_id,))]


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
        for channel in _channels(conn, country["code"], exclude_geo_blocked=exclude_geo_blocked):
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
            parts.append(f'group-title="{_clean(country_zh)}"')
            extinf = f'#EXTINF:{" ".join(parts)},{name}'
            for url in urls:
                lines.append(extinf)
                lines.append(url)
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
