"""M3U 播放列表解析、点播/YouTube 过滤与多源 feed 定义。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from app.matching import normalize_channel_name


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
