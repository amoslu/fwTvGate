import hashlib
import json

import pytest

from app.pipeline import (
    IngestResult,
    InvalidPayloadError,
    apply_country_channels,
    upsert_country,
    validate_channel_entries,
    validate_countries_metadata,
)
from app.playlist import build_playlist
from tests.helpers import insert_channel, insert_country, insert_stream

NOW = "2026-02-01T00:00:00+00:00"
LATER = "2026-02-02T00:00:00+00:00"


def _entry(nanoid, name, streams, *, languages=None, is_geo_blocked=False):
    return {
        "nanoid": nanoid,
        "name": name,
        "streams": list(streams),
        "languages": list(languages or []),
        "is_geo_blocked": is_geo_blocked,
    }


def test_validate_entries_skips_bad_and_keeps_good():
    data = [
        {"nanoid": "a", "name": "A", "sources": {"streams": ["http://a", "http://a", ""]}, "languages": ["zho"]},
        {"nanoid": "", "name": "B", "sources": {"streams": ["http://b"]}},
        {"nanoid": "c", "name": "C", "sources": {"streams": []}},
        "garbage",
    ]

    entries, skipped = validate_channel_entries(data)

    assert skipped == 3 and len(entries) == 1
    assert entries[0]["streams"] == ["http://a"] and entries[0]["languages"] == ["zho"]
    assert entries[0] == {
        "nanoid": "a",
        "name": "A",
        "streams": ["http://a"],
        "languages": ["zho"],
        "is_geo_blocked": False,
    }


def test_validate_entries_normalizes_and_filters_fields():
    data = [
        {
            "nanoid": "  n1  ",
            "name": "  CCTV-1  ",
            "sources": {"streams": [" http://a ", "  ", 123, "http://b", "http://a", None]},
            "languages": [" zho ", 5, None, "eng"],
            "isGeoBlocked": True,
            "extra": "ignored",
        },
        {
            "nanoid": "n2",
            "name": "N2",
            "sources": {"streams": ["http://c"]},
            "languages": "zho",
            "isGeoBlocked": 1,
        },
        {
            "nanoid": "n3",
            "name": "N3",
            "sources": {"streams": ["http://d"]},
            "languages": None,
            "isGeoBlocked": "true",
        },
        {
            "nanoid": "n4",
            "name": "N4",
            "sources": {"streams": ["http://e"]},
            "isGeoBlocked": False,
        },
        {
            "nanoid": "n5",
            "name": "N5",
            "sources": {"streams": ["http://f"]},
            "is_geo_blocked": True,
        },
    ]

    entries, skipped = validate_channel_entries(data)

    assert skipped == 0
    assert entries == [
        {
            "nanoid": "n1",
            "name": "CCTV-1",
            "streams": ["http://a", "http://b"],
            "languages": ["zho", "eng"],
            "is_geo_blocked": True,
        },
        {
            "nanoid": "n2",
            "name": "N2",
            "streams": ["http://c"],
            "languages": [],
            "is_geo_blocked": False,
        },
        {
            "nanoid": "n3",
            "name": "N3",
            "streams": ["http://d"],
            "languages": [],
            "is_geo_blocked": False,
        },
        {
            "nanoid": "n4",
            "name": "N4",
            "streams": ["http://e"],
            "languages": [],
            "is_geo_blocked": False,
        },
        {
            "nanoid": "n5",
            "name": "N5",
            "streams": ["http://f"],
            "languages": [],
            "is_geo_blocked": True,
        },
    ]


def test_validate_entries_rejects_malformed_items():
    bad = [
        "string",
        None,
        {"nanoid": "a", "name": "A", "sources": ["http://a"]},
        {"nanoid": "a", "name": "A", "sources": {"streams": "http://a"}},
        {"nanoid": "a", "name": "A", "sources": {"streams": ["", "  ", 7, None]}},
        {"nanoid": 123, "name": "A", "sources": {"streams": ["http://a"]}},
        {"nanoid": "a", "name": 123, "sources": {"streams": ["http://a"]}},
        {"nanoid": "   ", "name": "A", "sources": {"streams": ["http://a"]}},
        {"name": "A", "sources": {"streams": ["http://a"]}},
        {"nanoid": "a", "sources": {"streams": ["http://a"]}},
        {"nanoid": "a", "name": "A"},
    ]
    data = [{"nanoid": "ok", "name": "OK", "sources": {"streams": ["http://ok"]}}, *bad]

    entries, skipped = validate_channel_entries(data)

    assert [e["nanoid"] for e in entries] == ["ok"]
    assert skipped == len(bad)


def test_empty_array_is_valid():
    assert validate_channel_entries([]) == ([], 0)


@pytest.mark.parametrize(
    "data",
    [
        {"x": 1},
        None,
        "[]",
        42,
        [{"name": ""}],
        [{"nanoid": "a", "name": "A", "sources": {"streams": []}}],
        ["garbage"],
    ],
)
def test_non_array_or_all_invalid_raises(data):
    with pytest.raises(InvalidPayloadError):
        validate_channel_entries(data)


def test_validate_countries_metadata_keeps_valid_and_normalizes_counts():
    data = {
        "CN": {"country": " China ", "capital": "Beijing", "hasChannels": True, "channelCount": 77},
        "HK": {"country": "Hong Kong", "channelCount": "many"},
        "TW": {"country": "Taiwan"},
        "US": {"country": "United States", "channelCount": True},
        "GB": {"country": "United Kingdom", "channelCount": -1},
        "ES": {"country": "Spain", "channelCount": 12},
        "BAD": {"country": "Bad"},
        "C1": {"country": "Digit"},
        "éé": {"country": "Accent"},
        "FR": {"country": ""},
        "JP": {"country": "   "},
        "DE": {"country": 123},
        "IT": "not a dict",
    }

    result = validate_countries_metadata(data)

    assert result == {
        "CN": {"country": "China", "channelCount": 77},
        "HK": {"country": "Hong Kong", "channelCount": 0},
        "TW": {"country": "Taiwan", "channelCount": 0},
        "US": {"country": "United States", "channelCount": 0},
        "GB": {"country": "United Kingdom", "channelCount": -1},
        "ES": {"country": "Spain", "channelCount": 12},
    }


@pytest.mark.parametrize(
    "data",
    [
        None,
        [],
        "x",
        {},
        {"BAD": {"country": "X"}},
        {"CN": "x"},
        {"CN": {"country": ""}},
        {"CN": {"country": "  "}},
    ],
)
def test_invalid_countries_metadata_raises(data):
    with pytest.raises(InvalidPayloadError):
        validate_countries_metadata(data)


def test_upsert_country_inserts_new_with_safe_defaults(conn):
    upsert_country(conn, code="us", name_en="United States", name_zh="美国", channel_count=1558)

    row = conn.execute("SELECT * FROM countries WHERE code = 'us'").fetchone()
    assert row["name_en"] == "United States"
    assert row["name_zh"] == "美国"
    assert row["channel_count"] == 1558
    assert row["enabled"] == 0
    assert row["last_fetched_at"] is None
    assert row["fetch_status"] == "never"


def test_upsert_country_preserves_existing_state(conn):
    conn.execute(
        "UPDATE countries SET enabled = 1, last_fetched_at = ?, fetch_status = 'ok' WHERE code = 'cn'",
        (NOW,),
    )
    conn.commit()

    upsert_country(conn, code="cn", name_en="China", name_zh="中国", channel_count=77)

    row = conn.execute("SELECT * FROM countries WHERE code = 'cn'").fetchone()
    assert row["name_en"] == "China"
    assert row["name_zh"] == "中国"
    assert row["channel_count"] == 77
    assert row["enabled"] == 1
    assert row["last_fetched_at"] == NOW
    assert row["fetch_status"] == "ok"

    conn.execute("UPDATE countries SET enabled = 0 WHERE code = 'cn'")
    conn.commit()

    upsert_country(conn, code="cn", name_en="China", name_zh="中国", channel_count=70)

    row = conn.execute("SELECT * FROM countries WHERE code = 'cn'").fetchone()
    assert row["enabled"] == 0
    assert row["channel_count"] == 70


def test_apply_inserts_channels_dedupes_urls_and_links(conn):
    entries, skipped = validate_channel_entries(
        [
            {
                "nanoid": "a",
                "name": "Alpha",
                "sources": {"streams": ["http://shared", "http://a"]},
                "languages": ["zho"],
                "isGeoBlocked": True,
            },
            {
                "nanoid": "b",
                "name": "Beta",
                "sources": {"streams": ["http://shared", "http://b"]},
            },
        ]
    )
    assert skipped == 0

    result = apply_country_channels(conn, "cn", entries, skipped=1, now=NOW)

    assert result == IngestResult(seen=2, added=2, updated=0, removed=0, skipped=1)

    channels = conn.execute("SELECT * FROM channels WHERE country = 'cn' ORDER BY nanoid").fetchall()
    assert [c["nanoid"] for c in channels] == ["a", "b"]
    for ch, name, geo in [(channels[0], "Alpha", 1), (channels[1], "Beta", 0)]:
        assert ch["name_en"] == name
        assert ch["name_zh"] == name
        assert ch["translation_source"] == "none"
        assert ch["name_zh_manual"] is None
        assert ch["disabled"] == 0
        assert ch["removed_at"] is None
        assert ch["first_seen_at"] == NOW
        assert ch["last_seen_at"] == NOW
        assert ch["is_geo_blocked"] == geo
    assert json.loads(channels[0]["languages"]) == ["zho"]
    assert json.loads(channels[1]["languages"]) == []

    streams = conn.execute("SELECT id, url, url_hash, status, ever_ok, disabled FROM streams ORDER BY url").fetchall()
    assert [s["url"] for s in streams] == ["http://a", "http://b", "http://shared"]
    for stream in streams:
        assert stream["url_hash"] == hashlib.sha256(stream["url"].encode()).hexdigest()
        assert (stream["status"], stream["ever_ok"], stream["disabled"]) == ("unknown", 0, 0)

    ids = {c["nanoid"]: c["id"] for c in channels}
    sids = {s["url"]: s["id"] for s in streams}
    links = conn.execute("SELECT channel_id, stream_id FROM channel_streams").fetchall()
    assert {(link["channel_id"], link["stream_id"]) for link in links} == {
        (ids["a"], sids["http://shared"]),
        (ids["a"], sids["http://a"]),
        (ids["b"], sids["http://shared"]),
        (ids["b"], sids["http://b"]),
    }

    country = conn.execute("SELECT * FROM countries WHERE code = 'cn'").fetchone()
    assert country["last_fetched_at"] == NOW
    assert country["fetch_status"] == "ok"
    assert country["channel_count"] == 2


def test_apply_reuses_shared_streams_across_countries(conn):
    insert_country(conn, "hk", name_en="Hong Kong", name_zh="香港")

    apply_country_channels(conn, "cn", [_entry("cn1", "CN1", ["http://shared"])], skipped=0, now=NOW)
    result = apply_country_channels(conn, "hk", [_entry("hk1", "HK1", ["http://shared"])], skipped=0, now=NOW)

    assert result == IngestResult(seen=1, added=1, updated=0, removed=0, skipped=0)
    streams = conn.execute("SELECT id, url FROM streams").fetchall()
    assert [s["url"] for s in streams] == ["http://shared"]
    links = conn.execute("SELECT channel_id, stream_id FROM channel_streams").fetchall()
    assert len(links) == 2
    assert {link["stream_id"] for link in links} == {streams[0]["id"]}
    assert conn.execute("SELECT channel_count FROM countries WHERE code = 'hk'").fetchone()[0] == 1
    assert conn.execute("SELECT channel_count FROM countries WHERE code = 'cn'").fetchone()[0] == 1


def test_apply_updates_existing_preserves_manual_and_disabled(conn):
    start = "2026-01-01T00:00:00+00:00"
    channel_id = insert_channel(
        conn,
        nanoid="a",
        country="cn",
        name_en="Alpha Old",
        name_zh="旧译名",
        name_zh_manual="X",
        disabled=1,
        is_geo_blocked=0,
        languages=["eng"],
        removed_at="2026-01-15T00:00:00+00:00",
        translation_source="manual",
    )
    old_keep = insert_stream(conn, "http://keep", channel_id=channel_id, status="ok", ever_ok=1, latency_ms=100)
    old_drop = insert_stream(conn, "http://drop", channel_id=channel_id, status="ok", ever_ok=1, latency_ms=200)

    entries, _ = validate_channel_entries(
        [
            {
                "nanoid": "a",
                "name": "Alpha New",
                "sources": {"streams": ["http://keep", "http://fresh"]},
                "languages": ["zho", "yue"],
                "isGeoBlocked": True,
            }
        ]
    )

    result = apply_country_channels(conn, "cn", entries, skipped=0, now=NOW)

    assert result == IngestResult(seen=1, added=0, updated=1, removed=0, skipped=0)
    row = conn.execute("SELECT * FROM channels WHERE id = ?", (channel_id,)).fetchone()
    assert row["name_en"] == "Alpha New"
    assert row["name_zh"] == "旧译名"
    assert row["name_zh_manual"] == "X"
    assert row["translation_source"] == "manual"
    assert row["disabled"] == 1
    assert row["is_geo_blocked"] == 1
    assert json.loads(row["languages"]) == ["zho", "yue"]
    assert row["first_seen_at"] == start
    assert row["last_seen_at"] == NOW
    assert row["removed_at"] is None

    linked_urls = [
        r["url"]
        for r in conn.execute(
            "SELECT s.url FROM channel_streams cs JOIN streams s ON s.id = cs.stream_id "
            "WHERE cs.channel_id = ? ORDER BY s.url",
            (channel_id,),
        )
    ]
    assert linked_urls == ["http://fresh", "http://keep"]
    # Unlinked stream rows and their probe state are retained.
    assert conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0] == 3
    assert conn.execute("SELECT id FROM streams WHERE url = 'http://drop'").fetchone()["id"] == old_drop
    kept = conn.execute("SELECT status, ever_ok, latency_ms FROM streams WHERE id = ?", (old_keep,)).fetchone()
    assert (kept["status"], kept["ever_ok"], kept["latency_ms"]) == ("ok", 1, 100)


def test_apply_marks_missing_channels_removed_and_reappear_clears(conn):
    a = _entry("a", "A", ["http://a"])
    b = _entry("b", "B", ["http://b"])

    r1 = apply_country_channels(conn, "cn", [a, b], skipped=0, now=NOW)
    assert (r1.seen, r1.added, r1.updated, r1.removed) == (2, 2, 0, 0)

    r2 = apply_country_channels(conn, "cn", [a], skipped=0, now=LATER)
    assert r2 == IngestResult(seen=1, added=0, updated=1, removed=1, skipped=0)
    assert conn.execute("SELECT removed_at FROM channels WHERE country='cn' AND nanoid='b'").fetchone()[0] == LATER
    assert conn.execute("SELECT removed_at FROM channels WHERE nanoid='a'").fetchone()[0] is None
    assert conn.execute("SELECT channel_count FROM countries WHERE code='cn'").fetchone()[0] == 1

    # A channel that was already soft-deleted and is still missing keeps its original removed_at.
    missing_again = "2026-03-01T00:00:00+00:00"
    r3 = apply_country_channels(conn, "cn", [a], skipped=0, now=missing_again)
    assert r3 == IngestResult(seen=1, added=0, updated=1, removed=0, skipped=0)
    assert conn.execute("SELECT removed_at FROM channels WHERE nanoid='b'").fetchone()[0] == LATER
    assert conn.execute("SELECT channel_count FROM countries WHERE code='cn'").fetchone()[0] == 1

    reappear = "2026-04-01T00:00:00+00:00"
    r4 = apply_country_channels(conn, "cn", [b], skipped=0, now=reappear)
    assert r4 == IngestResult(seen=1, added=0, updated=1, removed=1, skipped=0)
    row_b = conn.execute("SELECT removed_at, last_seen_at FROM channels WHERE nanoid='b'").fetchone()
    assert row_b["removed_at"] is None
    assert row_b["last_seen_at"] == reappear
    assert conn.execute("SELECT removed_at FROM channels WHERE nanoid='a'").fetchone()[0] == reappear
    assert conn.execute("SELECT channel_count FROM countries WHERE code='cn'").fetchone()[0] == 1


def test_apply_soft_delete_and_count_are_scoped_to_country(conn):
    insert_country(conn, "hk", name_en="Hong Kong", name_zh="香港")
    apply_country_channels(conn, "hk", [_entry("hk1", "HK1", ["http://hk"])], skipped=0, now=NOW)
    apply_country_channels(conn, "cn", [_entry("cn1", "CN1", ["http://cn"])], skipped=0, now=NOW)

    result = apply_country_channels(conn, "cn", [], skipped=0, now=LATER)

    assert result == IngestResult(seen=0, added=0, updated=0, removed=1, skipped=0)
    assert conn.execute("SELECT removed_at FROM channels WHERE nanoid='hk1'").fetchone()[0] is None
    assert conn.execute("SELECT channel_count FROM countries WHERE code='hk'").fetchone()[0] == 1
    assert conn.execute("SELECT channel_count FROM countries WHERE code='cn'").fetchone()[0] == 0


def test_empty_entries_removes_all_channels_of_country(conn):
    channel_id = insert_channel(conn, nanoid="a", country="cn", name_en="Alpha", name_zh="阿尔法")
    insert_stream(conn, "http://a", channel_id=channel_id, status="ok", ever_ok=1, latency_ms=50)
    assert "http://a" in build_playlist(
        conn, country_code="cn", exclude_geo_blocked=False, output_all_streams=False
    )

    result = apply_country_channels(conn, "cn", [], skipped=0, now=NOW)

    assert result == IngestResult(seen=0, added=0, updated=0, removed=1, skipped=0)
    row = conn.execute("SELECT removed_at FROM channels WHERE id = ?", (channel_id,)).fetchone()
    assert row["removed_at"] == NOW
    country = conn.execute(
        "SELECT last_fetched_at, fetch_status, channel_count FROM countries WHERE code = 'cn'"
    ).fetchone()
    assert (country["last_fetched_at"], country["fetch_status"], country["channel_count"]) == (NOW, "ok", 0)
    playlist = build_playlist(conn, country_code="cn", exclude_geo_blocked=False, output_all_streams=False)
    assert playlist == "#EXTM3U\n"
    assert "http://a" not in playlist


def test_famelack_link_cleanup_preserves_m3u_links(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    entries, _ = validate_channel_entries([{"nanoid": "n1", "name": "A", "sources": {"streams": ["http://a/1", "http://a/2"]}}])
    apply_country_channels(conn, "cn", entries, skipped=0, now=NOW)
    cid = conn.execute("SELECT id FROM channels WHERE nanoid='n1'").fetchone()["id"]
    # 额外挂一条 collect 来源的线路
    s2 = insert_stream(conn, "http://m3u/only")
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id, source) VALUES (?,?,'collect')", (cid, s2))
    conn.commit()
    # 下一轮 famelack 只保留 http://a/1
    entries2, _ = validate_channel_entries([{"nanoid": "n1", "name": "A", "sources": {"streams": ["http://a/1"]}}])
    apply_country_channels(conn, "cn", entries2, skipped=0, now=LATER)
    rows = conn.execute(
        "SELECT s.url, cs.source FROM channel_streams cs JOIN streams s ON s.id=cs.stream_id WHERE cs.channel_id=? ORDER BY s.url",
        (cid,),
    ).fetchall()
    assert {(r["url"], r["source"]) for r in rows} == {("http://a/1", "famelack"), ("http://m3u/only", "collect")}
