from __future__ import annotations

import sqlite3
from pathlib import Path

from app.country_names import load_country_names_zh

SCHEMA = """
CREATE TABLE IF NOT EXISTS countries (
  code TEXT PRIMARY KEY, name_en TEXT NOT NULL DEFAULT '', name_zh TEXT NOT NULL DEFAULT '',
  channel_count INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 0,
  last_fetched_at TEXT, fetch_status TEXT NOT NULL DEFAULT 'never'
);
CREATE TABLE IF NOT EXISTS channels (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nanoid TEXT NOT NULL,
  country TEXT NOT NULL REFERENCES countries(code),
  name_en TEXT NOT NULL, name_zh TEXT NOT NULL DEFAULT '', name_zh_manual TEXT,
  translation_source TEXT NOT NULL DEFAULT 'none', languages TEXT NOT NULL DEFAULT '[]',
  is_geo_blocked INTEGER NOT NULL DEFAULT 0, disabled INTEGER NOT NULL DEFAULT 0,
  first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, removed_at TEXT,
  source TEXT NOT NULL DEFAULT 'famelack', group_title TEXT, canonical_key TEXT,
  UNIQUE (country, nanoid)
);
CREATE TABLE IF NOT EXISTS streams (
  id INTEGER PRIMARY KEY AUTOINCREMENT, url TEXT NOT NULL, url_hash TEXT NOT NULL UNIQUE,
  disabled INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'unknown',
  consecutive_failures INTEGER NOT NULL DEFAULT 0, ever_ok INTEGER NOT NULL DEFAULT 0,
  last_checked_at TEXT, last_ok_at TEXT, latency_ms INTEGER, last_error TEXT
);
CREATE TABLE IF NOT EXISTS channel_streams (
  channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  stream_id INTEGER NOT NULL REFERENCES streams(id) ON DELETE CASCADE,
  source TEXT NOT NULL DEFAULT 'famelack',
  PRIMARY KEY (channel_id, stream_id, source)
);
CREATE TABLE IF NOT EXISTS translations (
  name_key TEXT PRIMARY KEY, name_en TEXT NOT NULL, name_zh TEXT, source TEXT NOT NULL,
  updated_at TEXT NOT NULL, fail_count INTEGER NOT NULL DEFAULT 0, last_attempt_at TEXT
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS refresh_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, trigger TEXT NOT NULL, started_at TEXT NOT NULL,
  finished_at TEXT, status TEXT NOT NULL, summary TEXT, error TEXT
);
CREATE INDEX IF NOT EXISTS idx_channels_country ON channels(country);
CREATE INDEX IF NOT EXISTS idx_channel_streams_stream ON channel_streams(stream_id);
"""

# Indexes on columns added by _migrate are created there instead of in SCHEMA,
# because SCHEMA also runs against legacy tables that do not have those columns yet.

DEFAULT_COUNTRIES = ("cn", "hk", "tw")
M3U_COUNTRY_CODE = "m3u"


def connect(db_path: str | Path, *, check_same_thread: bool = True) -> sqlite3.Connection:
    conn = sqlite3.connect(
        str(db_path), timeout=10, check_same_thread=check_same_thread
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    channel_cols = {row["name"] for row in conn.execute("PRAGMA table_info(channels)")}
    for name, ddl in (
        ("source", "source TEXT NOT NULL DEFAULT 'famelack'"),
        ("group_title", "group_title TEXT"),
        ("canonical_key", "canonical_key TEXT"),
    ):
        if name not in channel_cols:
            conn.execute(f"ALTER TABLE channels ADD COLUMN {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_channels_source ON channels(source)")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_channels_canonical_key "
        "ON channels(canonical_key) WHERE canonical_key IS NOT NULL"
    )

    cs_cols = {row["name"] for row in conn.execute("PRAGMA table_info(channel_streams)")}
    if "source" not in cs_cols:
        conn.commit()
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute(
            "CREATE TABLE channel_streams_new ("
            "channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE, "
            "stream_id INTEGER NOT NULL REFERENCES streams(id) ON DELETE CASCADE, "
            "source TEXT NOT NULL DEFAULT 'famelack', "
            "PRIMARY KEY (channel_id, stream_id, source))"
        )
        conn.execute(
            "INSERT INTO channel_streams_new(channel_id, stream_id, source) "
            "SELECT channel_id, stream_id, 'famelack' FROM channel_streams"
        )
        conn.execute("DROP TABLE channel_streams")
        conn.execute("ALTER TABLE channel_streams_new RENAME TO channel_streams")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_channel_streams_stream "
            "ON channel_streams(stream_id)"
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys=ON")
    conn.commit()


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    _migrate(conn)
    names = load_country_names_zh()
    conn.executemany(
        "INSERT OR IGNORE INTO countries(code, name_en, name_zh, enabled) VALUES (?, '', ?, 1)",
        [(code, names[code]) for code in DEFAULT_COUNTRIES],
    )
    conn.execute(
        "INSERT OR IGNORE INTO countries(code, name_en, name_zh, enabled) VALUES (?, 'M3U', 'M3U', 0)",
        (M3U_COUNTRY_CODE,),
    )
    conn.commit()
