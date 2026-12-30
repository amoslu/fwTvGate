"""M3U 播放列表解析、点播/YouTube 过滤与多源 feed 定义。"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import urlparse

from app.matching import channel_keys, normalize_channel_name


class M3UParseError(Exception):
    pass


@dataclass(frozen=True)
class M3UEntry:
    name: str
    display_name: str
    group_title: str
    language: str
    url: str


@dataclass(frozen=True)
class M3UFeed:
    feed_id: str
    bases: tuple[str, ...]
    path: str


COLLECT_FEEDS: tuple[M3UFeed, ...] = (
    M3UFeed(
        feed_id="collect",
        bases=(
            "https://raw.githubusercontent.com/zilong7728/Collect-IPTV/refs/heads/main/",
            "https://cdn.jsdelivr.net/gh/zilong7728/Collect-IPTV@main/",
        ),
        path="best_sorted.m3u",
    ),
)

_HERBERT_BASES = (
    "https://m3u.ibert.me/",
    "https://cdn.jsdelivr.net/gh/HerbertHe/iptv-sources@gh-pages/",
)

# 已按名字升序排列；不含 o_all / all 聚合列表
_HERBERT_NAMES = (
    "cn",
    "cn_c",
    "cn_n",
    "cn_p",
    "cymz6_lives",
    "fmml_index",
    "fmml_ipv6",
    "fmml_itv",
    "j_home",
    "j_iptv",
    "o_cn",
    "o_s_cn",
    "o_s_cn_112114",
    "o_s_cn_cctv",
    "o_s_cn_cgtn",
    "q_bj_iptv_mobile",
    "q_bj_iptv_mobile_m",
    "q_bj_iptv_unicom",
    "q_bj_iptv_unicom_m",
    "y_g",
    "ycl_iptv",
)

HERBERT_FEEDS: tuple[M3UFeed, ...] = tuple(
    M3UFeed(feed_id=f"herbert:{name}", bases=_HERBERT_BASES, path=f"{name}.m3u")
    for name in _HERBERT_NAMES
)

DEFAULT_M3U_FEEDS: tuple[M3UFeed, ...] = COLLECT_FEEDS + HERBERT_FEEDS

_ATTR_RE = re.compile(
    r"""([A-Za-z0-9_-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s]+))"""
)


def _parse_attrs(text: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for match in _ATTR_RE.finditer(text):
        value = match.group(2) or match.group(3) or match.group(4) or ""
        attrs[match.group(1).lower()] = value.strip()
    return attrs


def parse_m3u(text: str) -> list[M3UEntry]:
    """解析 M3U 文本；缺少 #EXTM3U 头时抛出 M3UParseError。"""
    stripped = text.strip().lstrip("\ufeff").strip()
    if not stripped.startswith("#EXTM3U"):
        raise M3UParseError("not an M3U playlist: missing #EXTM3U header")

    entries: list[M3UEntry] = []
    extgrp = ""
    pending: tuple[str, str, str, str] | None = None

    for raw_line in stripped.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("#EXTINF:"):
            body = line[len("#EXTINF:"):]
            attrs_text, sep, display_name = body.rpartition(",")
            if not sep:
                attrs_text, display_name = body, ""
            attrs = _parse_attrs(attrs_text)
            display_name = display_name.strip()
            name = attrs.get("tvg-name", "") or display_name
            if not name:
                pending = None
                continue
            group_title = attrs.get("group-title", "") or extgrp
            language = attrs.get("tvg-language", "")
            pending = (name, display_name, group_title, language)
        elif line.startswith("#EXTGRP:"):
            extgrp = line[len("#EXTGRP:"):].strip()
        elif line.startswith("#"):
            continue
        else:
            if pending is None:
                continue
            name, display_name, group_title, language = pending
            pending = None
            if line.lower().startswith(("http://", "https://")):
                entries.append(
                    M3UEntry(
                        name=name,
                        display_name=display_name,
                        group_title=group_title,
                        language=language,
                        url=line,
                    )
                )
    return entries


_YOUTUBE_HOSTS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
})


def is_youtube_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = parsed.hostname
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    return (host or "").lower() in _YOUTUBE_HOSTS


_VOD_NAME_KEYWORDS = ("春晚", "合集", "回放", "完整版", "全集")
_YEAR_RE = re.compile(r"^\s*(?:19|20)\d{2}\s*年")
_VOD_PATH_SUFFIXES = (".mp4", ".mkv", ".avi", ".mov")
_VOD_GROUP = "其他频道"
_HUYA_YY_RE = re.compile(r"/(?:huya|yy)/\d+")


def _is_vod_name(name: str) -> bool:
    return (
        any(keyword in name for keyword in _VOD_NAME_KEYWORDS)
        or _YEAR_RE.match(name) is not None
    )


def _url_path(url: str) -> str:
    try:
        return urlparse(url).path.lower()
    except ValueError:
        return ""


def is_vod_entry(entry: M3UEntry) -> bool:
    if _is_vod_name(entry.name) or _is_vod_name(entry.display_name):
        return True
    path = _url_path(entry.url)
    if path.endswith(_VOD_PATH_SUFFIXES) or "/record/" in path:
        return True
    return entry.group_title == _VOD_GROUP and _HUYA_YY_RE.search(path) is not None


def entry_match_keys(entry: M3UEntry) -> list[str]:
    """返回用于频道匹配的归一化 key：去空、去重、保序。"""
    keys: list[str] = []
    for candidate in (entry.name, entry.display_name):
        key = normalize_channel_name(candidate)
        if key and key not in keys:
            keys.append(key)
    return keys


@dataclass
class M3UIngestResult:
    feeds_ok: int = 0
    entries: int = 0
    filtered_vod: int = 0
    filtered_youtube: int = 0
    filtered_invalid: int = 0
    created: int = 0
    merged: int = 0
    removed_channels: int = 0
    links_added: int = 0


def _url_hash(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def apply_m3u_feeds(
    conn: sqlite3.Connection,
    feed_entries: Sequence[tuple[str, Sequence[M3UEntry]]],
    *,
    now: str,
) -> M3UIngestResult:
    """将已解析的 M3U feed 入库，并与 famelack/已有 M3U 频道跨源合并。"""
    result = M3UIngestResult(feeds_ok=len(feed_entries))

    famelack_index: dict[str, list[int]] = {}
    m3u_index: dict[str, list[int]] = {}
    canonical_index: dict[str, list[int]] = {}
    m3u_channel_keys: dict[int, set[str]] = {}

    for row in conn.execute(
        "SELECT ch.id, ch.name_en, ch.name_zh, ch.name_zh_manual "
        "FROM channels ch JOIN countries co ON co.code = ch.country "
        "WHERE ch.source = 'famelack' AND ch.removed_at IS NULL AND co.enabled = 1 "
        "ORDER BY ch.id"
    ):
        for key in channel_keys(row["name_en"], row["name_zh"], row["name_zh_manual"]):
            famelack_index.setdefault(key, []).append(row["id"])

    for row in conn.execute(
        "SELECT id, name_en, name_zh, name_zh_manual FROM channels "
        "WHERE source = 'm3u' AND removed_at IS NULL ORDER BY id"
    ):
        keys = channel_keys(row["name_en"], row["name_zh"], row["name_zh_manual"])
        m3u_channel_keys[row["id"]] = keys
        for key in keys:
            m3u_index.setdefault(key, []).append(row["id"])

    for row in conn.execute(
        "SELECT id, canonical_key FROM channels "
        "WHERE source = 'm3u' AND canonical_key IS NOT NULL ORDER BY id"
    ):
        canonical_index.setdefault(row["canonical_key"], []).append(row["id"])

    def remove_m3u_keys(channel_id: int, keys: set[str]) -> None:
        for key in keys:
            ids = m3u_index.get(key)
            if ids and channel_id in ids:
                ids.remove(channel_id)
                if not ids:
                    del m3u_index[key]

    def set_m3u_keys(channel_id: int, keys: set[str]) -> None:
        old_keys = m3u_channel_keys.get(channel_id, set())
        remove_m3u_keys(channel_id, old_keys - keys)
        for key in keys - old_keys:
            m3u_index.setdefault(key, []).append(channel_id)
        m3u_channel_keys[channel_id] = keys

    for feed_id, entries in feed_entries:
        desired_links: set[tuple[int, int]] = set()
        for entry in entries:
            result.entries += 1
            if is_youtube_url(entry.url):
                result.filtered_youtube += 1
                continue
            if is_vod_entry(entry):
                result.filtered_vod += 1
                continue
            keys = entry_match_keys(entry)
            if not keys:
                result.filtered_invalid += 1
                continue

            target_id: int | None = None
            target_is_famelack = False
            for key in keys:
                famelack_ids = famelack_index.get(key)
                if famelack_ids:
                    target_id = min(famelack_ids)
                    target_is_famelack = True
                    break
                m3u_ids = m3u_index.get(key)
                if m3u_ids:
                    target_id = min(m3u_ids)
                    break
            if target_id is None:
                canonical_ids = canonical_index.get(keys[0])
                if canonical_ids:
                    target_id = min(canonical_ids)

            if target_id is None:
                canonical_key = keys[0]
                nanoid = "m3u:" + hashlib.sha1(canonical_key.encode()).hexdigest()[:16]
                group_title = entry.group_title.strip() or "其它"
                cur = conn.execute(
                    "INSERT INTO channels(nanoid, country, name_en, name_zh, "
                    "translation_source, languages, is_geo_blocked, disabled, "
                    "first_seen_at, last_seen_at, removed_at, source, group_title, canonical_key) "
                    "VALUES (?, 'm3u', ?, ?, 'none', '[]', 0, 0, ?, ?, NULL, 'm3u', ?, ?)",
                    (nanoid, entry.name, entry.name, now, now, group_title, canonical_key),
                )
                target_id = int(cur.lastrowid)
                result.created += 1
                set_m3u_keys(target_id, channel_keys(entry.name))
                canonical_index.setdefault(canonical_key, []).append(target_id)
            elif target_is_famelack:
                result.merged += 1
                retire_ids: set[int] = set()
                for key in keys:
                    retire_ids.update(m3u_index.get(key, ()))
                for old_id in sorted(retire_ids):
                    old_links = conn.execute(
                        "SELECT stream_id, source FROM channel_streams WHERE channel_id = ?",
                        (old_id,),
                    ).fetchall()
                    for link in old_links:
                        cur = conn.execute(
                            "INSERT OR IGNORE INTO channel_streams(channel_id, stream_id, source) "
                            "VALUES (?, ?, ?)",
                            (target_id, link["stream_id"], link["source"]),
                        )
                        if cur.rowcount > 0:
                            result.links_added += 1
                        if link["source"] == feed_id:
                            desired_links.add((target_id, link["stream_id"]))
                    conn.execute("DELETE FROM channel_streams WHERE channel_id = ?", (old_id,))
                    conn.execute("UPDATE channels SET removed_at = ? WHERE id = ?", (now, old_id))
                    result.removed_channels += 1
                    remove_m3u_keys(old_id, m3u_channel_keys.pop(old_id, set()))
            else:
                result.merged += 1
                row = conn.execute(
                    "SELECT name_en, name_zh, name_zh_manual, translation_source, group_title "
                    "FROM channels WHERE id = ?",
                    (target_id,),
                ).fetchone()
                new_name = row["name_en"]
                new_name_zh = row["name_zh"]
                if row["translation_source"] == "none" and row["name_zh_manual"] is None:
                    new_name = entry.name
                    new_name_zh = entry.name
                group_title = row["group_title"]
                if not (group_title or "").strip():
                    group_title = entry.group_title.strip() or "其它"
                conn.execute(
                    "UPDATE channels SET name_en = ?, name_zh = ?, group_title = ?, "
                    "last_seen_at = ?, removed_at = NULL WHERE id = ?",
                    (new_name, new_name_zh, group_title, now, target_id),
                )
                set_m3u_keys(
                    target_id,
                    channel_keys(new_name, new_name_zh, row["name_zh_manual"]),
                )

            url_hash = _url_hash(entry.url)
            conn.execute(
                "INSERT OR IGNORE INTO streams(url, url_hash, status, ever_ok, disabled) "
                "VALUES (?, ?, 'unknown', 0, 0)",
                (entry.url, url_hash),
            )
            stream_id = conn.execute(
                "SELECT id FROM streams WHERE url_hash = ?", (url_hash,)
            ).fetchone()["id"]
            cur = conn.execute(
                "INSERT OR IGNORE INTO channel_streams(channel_id, stream_id, source) "
                "VALUES (?, ?, ?)",
                (target_id, stream_id, feed_id),
            )
            if cur.rowcount > 0:
                result.links_added += 1
            desired_links.add((target_id, stream_id))

        for link in conn.execute(
            "SELECT channel_id, stream_id FROM channel_streams WHERE source = ?",
            (feed_id,),
        ).fetchall():
            if (link["channel_id"], link["stream_id"]) not in desired_links:
                conn.execute(
                    "DELETE FROM channel_streams "
                    "WHERE channel_id = ? AND stream_id = ? AND source = ?",
                    (link["channel_id"], link["stream_id"], feed_id),
                )

    orphan_rows = conn.execute(
        "SELECT id FROM channels WHERE source = 'm3u' AND removed_at IS NULL "
        "AND id NOT IN (SELECT DISTINCT channel_id FROM channel_streams)"
    ).fetchall()
    for row in orphan_rows:
        conn.execute("UPDATE channels SET removed_at = ? WHERE id = ?", (now, row["id"]))
        result.removed_channels += 1

    conn.commit()
    return result
