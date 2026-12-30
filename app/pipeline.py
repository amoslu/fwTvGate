from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from app import db
from app.country_names import load_country_names_zh
from app.fetcher import FetchError, Fetcher
from app.m3u import (
    DEFAULT_M3U_FEEDS,
    M3UEntry,
    M3UFeed,
    M3UParseError,
    apply_m3u_feeds,
    parse_m3u,
)
from app.playlist import regenerate_playlist
from app.prober import probe_and_record, select_stream_ids_for_probe
from app.settings import get_settings
from app.timeutil import now_iso
from app.translator import LlmClient, refresh_channel_names, translate_missing

_COUNTRY_CODE_RE = re.compile(r"[A-Za-z]{2}")
logger = logging.getLogger(__name__)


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


def _sync_channel_streams(
    conn: sqlite3.Connection, channel_id: int, urls: list[str], *, source: str = "famelack"
) -> None:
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
            "INSERT OR IGNORE INTO channel_streams(channel_id, stream_id, source) VALUES (?, ?, ?)",
            (channel_id, stream_id, source),
        )
        stream_ids.append(stream_id)
    if stream_ids:
        placeholders = ",".join("?" for _ in stream_ids)
        conn.execute(
            f"DELETE FROM channel_streams WHERE channel_id = ? AND source = ? "
            f"AND stream_id NOT IN ({placeholders})",
            (channel_id, source, *stream_ids),
        )
    else:
        conn.execute(
            "DELETE FROM channel_streams WHERE channel_id = ? AND source = ?",
            (channel_id, source),
        )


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


async def run_refresh_pipeline(
    *,
    db_path: Path,
    data_dir: Path,
    fetcher: Fetcher,
    llm: LlmClient | None,
    probe_client: httpx.AsyncClient,
    trigger: str,
    now: Callable[[], str] = now_iso,
    m3u_feeds: Sequence[M3UFeed] = DEFAULT_M3U_FEEDS,
) -> dict[str, Any]:
    run_id: int | None = None
    status = "failed"
    errors: list[str] = []
    countries_fetched = 0
    countries_failed: list[str] = []
    ingest = {"added": 0, "updated": 0, "removed": 0, "skipped": 0}
    translation = {"missing": 0, "translated": 0, "failed": 0, "skipped": 0}
    probe = {"checked": 0, "ok": 0, "failed": 0}
    playlist_bytes = 0
    m3u_summary: dict[str, Any] = {
        "feeds_ok": 0,
        "feeds_failed": [],
        "entries": 0,
        "filtered_vod": 0,
        "filtered_youtube": 0,
        "filtered_invalid": 0,
        "created": 0,
        "merged": 0,
        "removed_channels": 0,
        "links_added": 0,
    }

    conn: sqlite3.Connection | None = None
    try:
        conn = db.connect(db_path)
        now_str = now()
        cur = conn.execute(
            "INSERT INTO refresh_runs(trigger, started_at, status) VALUES (?, ?, 'running')",
            (trigger, now_str),
        )
        run_id = int(cur.lastrowid)
        conn.commit()
        settings = get_settings(conn)

        famelack_failed = False
        try:
            countries_meta = validate_countries_metadata(await fetcher.fetch_countries_metadata())
            languages_meta = await fetcher.fetch_languages_metadata()
            if not isinstance(languages_meta, dict):
                raise InvalidPayloadError("languages metadata must be an object")
        except (FetchError, InvalidPayloadError) as exc:
            famelack_failed = True
            errors.append(f"{type(exc).__name__}: {exc}")
        else:
            zh_names = load_country_names_zh()
            existing_zh = {
                row["code"]: row["name_zh"]
                for row in conn.execute("SELECT code, name_zh FROM countries").fetchall()
            }
            for raw_code, meta in countries_meta.items():
                code = raw_code.lower()
                name_en = meta["country"]
                name_zh = zh_names.get(code) or (existing_zh.get(code) or "").strip() or name_en
                upsert_country(
                    conn,
                    code=code,
                    name_en=name_en,
                    name_zh=name_zh,
                    channel_count=meta["channelCount"],
                )

            enabled_codes = [
                row["code"]
                for row in conn.execute(
                    "SELECT code FROM countries WHERE enabled = 1 ORDER BY code ASC"
                )
            ]
            for code in enabled_codes:
                try:
                    payload = await fetcher.fetch_country(code)
                    entries, skipped = validate_channel_entries(payload)
                except (FetchError, InvalidPayloadError) as exc:
                    errors.append(f"country {code}: {type(exc).__name__}: {exc}")
                    countries_failed.append(code)
                    conn.execute(
                        "UPDATE countries SET fetch_status = 'error', last_fetched_at = ? "
                        "WHERE code = ?",
                        (now_str, code),
                    )
                    conn.commit()
                    continue
                result = apply_country_channels(conn, code, entries, skipped=skipped, now=now_str)
                countries_fetched += 1
                ingest["added"] += result.added
                ingest["updated"] += result.updated
                ingest["removed"] += result.removed
                ingest["skipped"] += result.skipped

        feeds_failed: list[str] = []
        feed_entries: list[tuple[str, list[M3UEntry]]] = []
        if m3u_feeds:
            semaphore = asyncio.Semaphore(8)

            async def _fetch_feed(feed: M3UFeed) -> str:
                async with semaphore:
                    return await fetcher.fetch_text_from(feed.bases, feed.path)

            outcomes = await asyncio.gather(
                *(_fetch_feed(feed) for feed in m3u_feeds), return_exceptions=True
            )
            for feed, outcome in zip(m3u_feeds, outcomes):
                if isinstance(outcome, BaseException):
                    if not isinstance(outcome, FetchError):
                        raise outcome
                    errors.append(
                        f"m3u feed {feed.feed_id}: {type(outcome).__name__}: {outcome}"
                    )
                    feeds_failed.append(feed.feed_id)
                    continue
                try:
                    feed_m3u_entries = parse_m3u(outcome)
                except M3UParseError as exc:
                    errors.append(f"m3u feed {feed.feed_id}: {type(exc).__name__}: {exc}")
                    feeds_failed.append(feed.feed_id)
                    continue
                feed_entries.append((feed.feed_id, feed_m3u_entries))
        if feed_entries:
            m3u_result = apply_m3u_feeds(conn, feed_entries, now=now_str)
            m3u_summary["feeds_ok"] = m3u_result.feeds_ok
            for key in (
                "entries",
                "filtered_vod",
                "filtered_youtube",
                "filtered_invalid",
                "created",
                "merged",
                "removed_channels",
                "links_added",
            ):
                m3u_summary[key] = int(getattr(m3u_result, key))
        m3u_summary["feeds_failed"] = feeds_failed

        if famelack_failed and not feed_entries:
            status = "failed"
        else:
            pending_names = [
                row["name_en"]
                for row in conn.execute(
                    "SELECT DISTINCT ch.name_en FROM channels ch "
                    "JOIN countries co ON co.code = ch.country "
                    "WHERE ch.removed_at IS NULL AND co.enabled = 1 "
                    "AND ch.translation_source = 'none' AND ch.source = 'famelack'"
                )
            ]
            translated = await translate_missing(conn, pending_names, llm)
            for key in translation:
                translation[key] = int(translated.get(key, 0))
            refresh_channel_names(conn)

            stream_ids = select_stream_ids_for_probe(
                conn, ttl_hours=settings.probe_ttl_hours, now=now_str
            )
            probed = await probe_and_record(
                conn,
                stream_ids,
                probe_client,
                timeout=settings.probe_timeout_seconds,
                user_agent=settings.user_agent,
                concurrency=settings.probe_concurrency,
                threshold=settings.failure_threshold,
            )
            for key in probe:
                probe[key] = int(probed.get(key, 0))

            content = regenerate_playlist(conn, settings, data_dir)
            playlist_bytes = len(content.encode("utf-8"))
            status = (
                "partial"
                if (famelack_failed or countries_failed or m3u_summary["feeds_failed"])
                else "success"
            )
    except Exception as exc:
        status = "failed"
        errors.append(f"{type(exc).__name__}: {exc}")
        if conn is not None:
            conn.rollback()
    finally:
        summary = {
            "run_id": run_id if run_id is not None else 0,
            "status": status,
            "trigger": trigger,
            "countries_fetched": countries_fetched,
            "countries_failed": countries_failed,
            "ingest": ingest,
            "translation": translation,
            "probe": probe,
            "playlist_bytes": playlist_bytes,
            "errors": errors,
            "m3u": m3u_summary,
        }
        if conn is not None:
            try:
                if run_id is not None:
                    conn.execute(
                        "UPDATE refresh_runs SET finished_at = ?, status = ?, summary = ?, error = ? "
                        "WHERE id = ?",
                        (
                            now(),
                            status,
                            json.dumps(summary, ensure_ascii=False),
                            "; ".join(errors) or None,
                            run_id,
                        ),
                    )
                    conn.commit()
            except Exception:
                pass
            finally:
                conn.close()
    return summary


def has_successful_run(conn: sqlite3.Connection) -> bool:
    row = conn.execute(
        "SELECT 1 FROM refresh_runs WHERE status IN ('success', 'partial') LIMIT 1"
    ).fetchone()
    return row is not None


class RefreshManager:
    """Single-flight refresh runner: one run at a time, queued requests coalesce."""

    def __init__(self, run_fn: Callable[[str], Awaitable[dict[str, Any]]]) -> None:
        self._run_fn = run_fn
        self._task: asyncio.Task[None] | None = None
        self._pending = False
        self._current_trigger: str | None = None
        self._current_started_at: str | None = None
        self._lock = asyncio.Lock()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    @property
    def pending(self) -> bool:
        return self._pending

    @property
    def current_trigger(self) -> str | None:
        return self._current_trigger

    @property
    def current_started_at(self) -> str | None:
        return self._current_started_at

    def request(self, trigger: str) -> str:
        if self.running:
            self._pending = True
            return "queued"
        self._pending = False
        self._current_trigger = trigger
        self._current_started_at = now_iso()
        self._task = asyncio.create_task(self._drain(trigger))
        return "started"

    async def _drain(self, trigger: str) -> None:
        while True:
            async with self._lock:
                try:
                    await self._run_fn(trigger)
                except Exception:
                    logger.exception("refresh run failed (trigger=%s)", trigger)
                finally:
                    self._current_trigger = None
                    self._current_started_at = None
                    # Consume the queued flag only after the run: a request may arrive
                    # before the background task starts or while run_fn is executing.
                    queued = self._pending
                    self._pending = False
            if not queued:
                return
            trigger = "queued"
            self._current_trigger = trigger
            self._current_started_at = now_iso()

    async def wait_idle(self) -> None:
        while self._task is not None and not self._task.done():
            await self._task
