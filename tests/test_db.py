import sqlite3

import pytest

from app import db


def test_init_db_is_idempotent_and_seeds_defaults(conn):
    db.init_db(conn)  # 再跑一次不报错
    rows = {r["code"]: r for r in conn.execute("SELECT * FROM countries")}
    assert set(rows) == {"cn", "hk", "tw", "m3u"}
    assert {code for code, row in rows.items() if row["enabled"] == 1} == {"cn", "hk", "tw"}
    assert rows["m3u"]["enabled"] == 0
    assert rows["m3u"]["name_en"] == "M3U"
    assert rows["m3u"]["name_zh"] == "M3U"
    assert rows["cn"]["name_zh"] == "中国"


def test_all_tables_exist(conn):
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"countries", "channels", "streams", "channel_streams",
            "translations", "settings", "refresh_runs"} <= names


LEGACY_SCHEMA = """
CREATE TABLE countries (
  code TEXT PRIMARY KEY, name_en TEXT NOT NULL DEFAULT '', name_zh TEXT NOT NULL DEFAULT '',
  channel_count INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 0,
  last_fetched_at TEXT, fetch_status TEXT NOT NULL DEFAULT 'never'
);
CREATE TABLE channels (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nanoid TEXT NOT NULL,
  country TEXT NOT NULL REFERENCES countries(code),
  name_en TEXT NOT NULL, name_zh TEXT NOT NULL DEFAULT '', name_zh_manual TEXT,
  translation_source TEXT NOT NULL DEFAULT 'none', languages TEXT NOT NULL DEFAULT '[]',
  is_geo_blocked INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, removed_at TEXT,
  UNIQUE (country, nanoid)
);
CREATE TABLE streams (
  id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, url_hash TEXT NOT NULL UNIQUE,
  disabled INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'unknown',
  consecutive_failures INTEGER NOT NULL DEFAULT 0, ever_ok INTEGER NOT NULL DEFAULT 0,
  last_checked_at TEXT, last_ok_at TEXT, latency_ms INTEGER, last_error TEXT
);
CREATE TABLE channel_streams (
  channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  stream_id INTEGER NOT NULL REFERENCES streams(id) ON DELETE CASCADE,
  PRIMARY KEY (channel_id, stream_id)
);
CREATE TABLE translations (
  name_key TEXT PRIMARY KEY, name_en TEXT NOT NULL, name_zh TEXT, source TEXT NOT NULL,
  updated_at TEXT NOT NULL, fail_count INTEGER NOT NULL DEFAULT 0, last_attempt_at TEXT
);
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE refresh_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, trigger TEXT NOT NULL, started_at TEXT NOT NULL,
  finished_at TEXT, status TEXT NOT NULL, summary TEXT, error TEXT
);
"""


def test_fresh_schema_has_source_columns_and_sentinel(conn):
    assert db.M3U_COUNTRY_CODE == "m3u"
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(channels)")}
    assert {"source", "group_title", "canonical_key"} <= cols
    cs_cols = {r["name"] for r in conn.execute("PRAGMA table_info(channel_streams)")}
    assert "source" in cs_cols
    row = conn.execute("SELECT name_en, name_zh, enabled FROM countries WHERE code='m3u'").fetchone()
    assert row is not None and row["enabled"] == 0


def test_canonical_key_unique_partial(conn):
    base = ("INSERT INTO channels(nanoid, country, name_en, source, first_seen_at, last_seen_at, canonical_key) "
            "VALUES (?, 'm3u', ?, 'm3u', 'T', 'T', ?)")
    conn.execute(base, ("m3u:1", "A", "key1"))
    conn.execute(base, ("m3u:2", "B", None))
    conn.execute(base, ("m3u:3", "C", None))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(base, ("m3u:4", "D", "key1"))


def test_migration_from_legacy_schema_preserves_data(tmp_path):
    conn = db.connect(tmp_path / "legacy.db")
    conn.executescript(LEGACY_SCHEMA)
    conn.execute("INSERT INTO countries(code, name_en, name_zh, enabled) VALUES ('cn','China','中国',1)")
    conn.execute("INSERT INTO channels(nanoid, country, name_en, name_zh, first_seen_at, last_seen_at) "
                 "VALUES ('n1','cn','CCTV-1','央视一套','T','T')")
    conn.execute("INSERT INTO streams(url, url_hash) VALUES ('http://a','h1')")
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id) VALUES (1,1)")
    conn.commit()
    db.init_db(conn)
    db.init_db(conn)  # 幂等
    ch = conn.execute("SELECT source, group_title, canonical_key FROM channels WHERE id=1").fetchone()
    assert tuple(ch) == ("famelack", None, None)
    assert conn.execute("SELECT channel_id, stream_id, source FROM channel_streams").fetchall()[0][:] == (1, 1, "famelack")
    assert conn.execute("SELECT 1 FROM countries WHERE code='m3u'").fetchone() is not None
    conn.close()
