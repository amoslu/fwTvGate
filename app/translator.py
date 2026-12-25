from __future__ import annotations

import json
import sqlite3
from functools import lru_cache
from pathlib import Path

from app.timeutil import now_iso

_DATA_FILE = Path(__file__).resolve().parent / "data" / "channel_dict.json"


def normalize_name_key(name: str) -> str:
    return " ".join(name.strip().lower().split())


@lru_cache(maxsize=1)
def load_builtin_dict() -> dict[str, str]:
    data = json.loads(_DATA_FILE.read_text(encoding="utf-8"))
    return {normalize_name_key(name_en): name_zh for name_en, name_zh in data.items()}


def ensure_dict_translations(conn: sqlite3.Connection) -> int:
    entries = load_builtin_dict()
    updated_at = now_iso()
    before = conn.total_changes
    conn.executemany(
        "INSERT OR IGNORE INTO translations(name_key, name_en, name_zh, source, updated_at) "
        "VALUES (?, ?, ?, 'dict', ?)",
        [(key, key, name_zh, updated_at) for key, name_zh in entries.items()],
    )
    return conn.total_changes - before


def _translation_row(conn: sqlite3.Connection, name_key: str, *, source: str | None = None):
    sql = (
        "SELECT name_zh, source FROM translations "
        "WHERE name_key = ? AND name_zh IS NOT NULL AND TRIM(name_zh) != ''"
    )
    params: list[str] = [name_key]
    if source is not None:
        sql += " AND source = ?"
        params.append(source)
    return conn.execute(sql, params).fetchone()


def lookup_translation(conn: sqlite3.Connection, name_key: str) -> tuple[str, str] | None:
    key = normalize_name_key(name_key)
    if not key:
        return None
    row = _translation_row(conn, key, source="manual")
    if row is not None:
        return row["name_zh"], "manual"
    builtin = load_builtin_dict()
    if key in builtin:
        return builtin[key], "dict"
    row = _translation_row(conn, key)
    if row is not None:
        return row["name_zh"], row["source"]
    return None


def resolve_channel_name(
    conn: sqlite3.Connection, name_en: str, name_zh_manual: str | None
) -> tuple[str, str]:
    if name_zh_manual is not None and name_zh_manual.strip():
        return name_zh_manual.strip(), "manual"
    key = normalize_name_key(name_en)
    if key:
        found = lookup_translation(conn, key)
        if found is not None:
            return found
    return name_en.strip() or name_en, "none"


def refresh_channel_names(conn: sqlite3.Connection, *, channel_id: int | None = None) -> int:
    if channel_id is None:
        rows = conn.execute("SELECT id, name_en, name_zh_manual FROM channels").fetchall()
    else:
        rows = conn.execute(
            "SELECT id, name_en, name_zh_manual FROM channels WHERE id = ?", (channel_id,)
        ).fetchall()
    changed = 0
    for row in rows:
        name_zh, source = resolve_channel_name(conn, row["name_en"], row["name_zh_manual"])
        cur = conn.execute(
            "UPDATE channels SET name_zh = ?, translation_source = ? "
            "WHERE id = ? AND (name_zh IS NOT ? OR translation_source IS NOT ?)",
            (name_zh, source, row["id"], name_zh, source),
        )
        changed += cur.rowcount
    conn.commit()
    return changed
