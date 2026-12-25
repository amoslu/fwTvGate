from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from typing import Any

_FLOAT_FIELDS = frozenset(
    {"refresh_interval_hours", "probe_timeout_seconds", "probe_ttl_hours"}
)
_INT_MIN = {"probe_concurrency": 1, "failure_threshold": 1}
_BOOL_FIELDS = frozenset({"exclude_geo_blocked", "output_all_streams"})


@dataclass
class Settings:
    refresh_interval_hours: float = 6
    probe_concurrency: int = 16
    probe_timeout_seconds: float = 8
    probe_ttl_hours: float = 6
    failure_threshold: int = 3
    exclude_geo_blocked: bool = True
    output_all_streams: bool = False
    user_agent: str = "fwTvGate/1.0"


_KNOWN_FIELDS = frozenset(f.name for f in fields(Settings))


def _coerce(key: str, value: Any) -> Any:
    if key in _FLOAT_FIELDS:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number")
        try:
            value = float(value)
        except OverflowError as exc:
            raise ValueError(f"{key} must be > 0") from exc
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{key} must be > 0")
        return value
    if key in _INT_MIN:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{key} must be an integer")
        if value < _INT_MIN[key]:
            raise ValueError(f"{key} must be >= {_INT_MIN[key]}")
        return value
    if key in _BOOL_FIELDS:
        if not isinstance(value, bool):
            raise ValueError(f"{key} must be a bool")
        return value
    if key == "user_agent":
        if not isinstance(value, str) or not value.strip():
            raise ValueError("user_agent must be a non-empty string")
        return value
    raise ValueError(f"unknown setting: {key}")


def get_settings(conn: sqlite3.Connection) -> Settings:
    values = {f.name: f.default for f in fields(Settings)}
    for key, raw in conn.execute("SELECT key, value FROM settings"):
        if key not in _KNOWN_FIELDS:
            continue
        try:
            values[key] = _coerce(key, json.loads(raw))
        except (ValueError, TypeError):
            continue
    return Settings(**values)


def put_settings(conn: sqlite3.Connection, updates: Mapping[str, Any]) -> Settings:
    coerced: dict[str, Any] = {}
    for key, value in updates.items():
        if key not in _KNOWN_FIELDS:
            raise ValueError(f"unknown setting: {key}")
        coerced[key] = _coerce(key, value)

    current = asdict(get_settings(conn))
    current.update(coerced)
    merged = Settings(**current)

    for key, value in coerced.items():
        conn.execute(
            "INSERT INTO settings(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
    conn.commit()
    return merged
