from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any

_COUNTRY_CODE_RE = re.compile(r"[A-Za-z]{2}")


class InvalidPayloadError(Exception):
    """Raised when an upstream payload does not have the expected structure."""


@dataclass(frozen=True)
class IngestResult:
    seen: int
    added: int
    updated: int
    removed: int
    skipped: int


def validate_countries_metadata(data: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(data, dict):
        raise InvalidPayloadError("countries metadata must be an object")
    result: dict[str, dict[str, Any]] = {}
    for code, meta in data.items():
        if not (isinstance(code, str) and _COUNTRY_CODE_RE.fullmatch(code)):
            continue
        if not isinstance(meta, dict):
            continue
        country = meta.get("country")
        if not isinstance(country, str):
            continue
        country = country.strip()
        if not country:
            continue
        channel_count = meta.get("channelCount")
        if not isinstance(channel_count, int) or isinstance(channel_count, bool):
            channel_count = 0
        result[code] = {"country": country, "channelCount": channel_count}
    if not result:
        raise InvalidPayloadError("countries metadata has no valid entries")
    return result


def _clean_streams(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    streams: list[str] = []
    seen: set[str] = set()
    for value in raw:
        if not isinstance(value, str):
            continue
        url = value.strip()
        if url and url not in seen:
            seen.add(url)
            streams.append(url)
    return streams


def _validate_channel_entry(item: Any) -> dict[str, Any] | None:
    if not isinstance(item, dict):
        return None
    nanoid = item.get("nanoid")
    name = item.get("name")
    if not isinstance(nanoid, str) or not isinstance(name, str):
        return None
    nanoid = nanoid.strip()
    name = name.strip()
    if not nanoid or not name:
        return None
    sources = item.get("sources")
    if not isinstance(sources, dict):
        return None
    streams = _clean_streams(sources.get("streams"))
    if not streams:
        return None
    raw_languages = item.get("languages")
    if isinstance(raw_languages, list):
        languages = [lang.strip() for lang in raw_languages if isinstance(lang, str)]
    else:
        languages = []
    return {
        "nanoid": nanoid,
        "name": name,
        "streams": streams,
        "languages": languages,
        "is_geo_blocked": item.get("isGeoBlocked", item.get("is_geo_blocked", False)) is True,
    }


def validate_channel_entries(data: Any) -> tuple[list[dict[str, Any]], int]:
    if not isinstance(data, list):
        raise InvalidPayloadError("country channel payload must be an array")
    if not data:
        return [], 0
    entries: list[dict[str, Any]] = []
    for item in data:
        entry = _validate_channel_entry(item)
        if entry is not None:
            entries.append(entry)
    if not entries:
        raise InvalidPayloadError("country channel payload has no valid entries")
    return entries, len(data) - len(entries)


def upsert_country(
    conn: sqlite3.Connection,
    *,
    code: str,
    name_en: str,
    name_zh: str,
    channel_count: int,
) -> None:
    conn.execute(
        "INSERT INTO countries(code, name_en, name_zh, channel_count) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(code) DO UPDATE SET "
        "name_en = excluded.name_en, name_zh = excluded.name_zh, channel_count = excluded.channel_count",
        (code, name_en, name_zh, channel_count),
    )
    conn.commit()


def _url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def _sync_channel_streams(conn: sqlite3.Connection, channel_id: int, urls: list[str]) -> None:
    stream_ids: list[int] = []
    for url in urls:
        url_hash = _url_hash(url)
        conn.execute(
            "INSERT OR IGNORE INTO streams(url, url_hash, status, ever_ok, disabled) "
            "VALUES (?, ?, 'unknown', 0, 0)",
            (url, url_hash),
        )
        stream_id = conn.execute("SELECT id FROM streams WHERE url_hash = ?", (url_hash,)).fetchone()["id"]
        conn.execute(
            "INSERT OR IGNORE INTO channel_streams(channel_id, stream_id) VALUES (?, ?)",
            (channel_id, stream_id),
        )
        stream_ids.append(stream_id)
    if stream_ids:
        placeholders = ",".join("?" for _ in stream_ids)
        conn.execute(
            f"DELETE FROM channel_streams WHERE channel_id = ? AND stream_id NOT IN ({placeholders})",
            (channel_id, *stream_ids),
        )
    else:
        conn.execute("DELETE FROM channel_streams WHERE channel_id = ?", (channel_id,))


def apply_country_channels(
    conn: sqlite3.Connection,
    country: str,
    entries: list[dict[str, Any]],
    *,
    skipped: int,
    now: str,
) -> IngestResult:
    added = 0
    updated = 0
    seen_nanoids: set[str] = set()
    for entry in entries:
        nanoid = entry["nanoid"]
        seen_nanoids.add(nanoid)
        languages_json = json.dumps(entry["languages"])
        geo_blocked = 1 if entry["is_geo_blocked"] else 0
        row = conn.execute(
            "SELECT id FROM channels WHERE country = ? AND nanoid = ?",
            (country, nanoid),
        ).fetchone()
        if row is None:
            cur = conn.execute(
                "INSERT INTO channels(nanoid, country, name_en, name_zh, translation_source, "
                "languages, is_geo_blocked, disabled, first_seen_at, last_seen_at, removed_at) "
                "VALUES (?, ?, ?, ?, 'none', ?, ?, 0, ?, ?, NULL)",
                (nanoid, country, entry["name"], entry["name"], languages_json, geo_blocked, now, now),
            )
            channel_id = cur.lastrowid
            added += 1
        else:
            channel_id = row["id"]
            conn.execute(
                "UPDATE channels SET name_en = ?, languages = ?, is_geo_blocked = ?, "
                "last_seen_at = ?, removed_at = NULL WHERE id = ?",
                (entry["name"], languages_json, geo_blocked, now, channel_id),
            )
            updated += 1
        _sync_channel_streams(conn, channel_id, entry["streams"])

    removed = 0
    live_rows = conn.execute(
        "SELECT id, nanoid FROM channels WHERE country = ? AND removed_at IS NULL",
        (country,),
    ).fetchall()
    for row in live_rows:
        if row["nanoid"] not in seen_nanoids:
            conn.execute("UPDATE channels SET removed_at = ? WHERE id = ?", (now, row["id"]))
            removed += 1

    channel_count = conn.execute(
        "SELECT COUNT(*) FROM channels WHERE country = ? AND removed_at IS NULL",
        (country,),
    ).fetchone()[0]
    conn.execute(
        "UPDATE countries SET last_fetched_at = ?, fetch_status = 'ok', channel_count = ? WHERE code = ?",
        (now, channel_count, country),
    )
    conn.commit()
    return IngestResult(
        seen=len(entries),
        added=added,
        updated=updated,
        removed=removed,
        skipped=skipped,
    )
