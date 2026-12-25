from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from functools import lru_cache
from pathlib import Path

import httpx

from app.config import Config
from app.timeutil import now_iso

_DATA_FILE = Path(__file__).resolve().parent / "data" / "channel_dict.json"

LLM_MAX_ATTEMPTS = 2
LLM_BATCH_SIZE = 50
SYSTEM_PROMPT = (
    "你是电视频道名称翻译助手。把用户提供的英文电视频道名翻译成简体中文常用台名，"
    "保留品牌缩写。只返回 JSON 对象，键为原英文名，值为中文名，不要输出其他文字。"
)


class LLMError(Exception):
    pass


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


def _strip_markdown_fence(text: str) -> str:
    text = text.strip()
    if not text.startswith("```"):
        return text
    body = text[3:]
    newline = body.find("\n")
    if newline == -1:
        if body[:4].lower() == "json":
            body = body[4:]
    elif body[:newline].strip().lower() in ("", "json"):
        body = body[newline + 1 :]
    body = body.rstrip()
    if body.endswith("```"):
        body = body[:-3]
    return body.strip()


def _parse_batch_content(content: str, names: list[str]) -> dict[str, str]:
    text = _strip_markdown_fence(content)
    try:
        data = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise LLMError("LLM 返回内容不是合法 JSON") from exc
    if not isinstance(data, dict) or set(data.keys()) != set(names):
        raise LLMError("LLM 返回的对象键与请求不一致")
    result: dict[str, str] = {}
    for name, value in data.items():
        if not isinstance(value, str) or not value.strip():
            raise LLMError("LLM 返回的译文为空")
        result[name] = value.strip()
    return result


class LlmClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        client: httpx.AsyncClient,
        *,
        timeout: float = 120.0,
        batch_size: int = LLM_BATCH_SIZE,
    ) -> None:
        self.base_url = base_url
        self.api_key = api_key
        self.model = model
        self.client = client
        self.timeout = timeout
        self.batch_size = batch_size

    @classmethod
    def from_config(cls, config: Config, client: httpx.AsyncClient) -> LlmClient | None:
        if not config.llm_enabled:
            return None
        return cls(
            base_url=config.llm_base_url,
            api_key=config.llm_api_key,
            model=config.llm_model,
            client=client,
        )

    async def translate_batch(self, names: list[str]) -> dict[str, str]:
        url = f"{self.base_url.rstrip('/')}/chat/completions"
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": json.dumps(names, ensure_ascii=False)},
            ],
            "temperature": 0,
        }
        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            response = await self.client.post(
                url, headers=headers, json=body, timeout=self.timeout
            )
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise LLMError(f"LLM 请求失败: {exc}") from exc
        if not response.is_success:
            raise LLMError(f"LLM 返回 HTTP {response.status_code}")
        try:
            payload = response.json()
            content = payload["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError("LLM 响应结构异常") from exc
        if not isinstance(content, str):
            raise LLMError("LLM 响应内容不是字符串")
        return _parse_batch_content(content, names)


async def translate_missing(
    conn: sqlite3.Connection, names: Iterable[str], llm: LlmClient | None
) -> dict[str, int]:
    ensure_dict_translations(conn)
    conn.commit()

    first_names: dict[str, str] = {}
    for raw_name in names:
        key = normalize_name_key(raw_name)
        if key and key not in first_names:
            first_names[key] = raw_name.strip()

    missing_keys = [key for key in first_names if lookup_translation(conn, key) is None]
    result = {
        "missing": len(missing_keys),
        "translated": 0,
        "failed": 0,
        "skipped": 0,
    }
    if llm is None:
        return result

    pending: list[str] = []
    for key in missing_keys:
        row = conn.execute(
            "SELECT fail_count FROM translations WHERE name_key = ?", (key,)
        ).fetchone()
        if row is not None and row[0] >= LLM_MAX_ATTEMPTS:
            result["skipped"] += 1
        else:
            pending.append(key)

    for start in range(0, len(pending), llm.batch_size):
        batch_keys = pending[start : start + llm.batch_size]
        batch_names = [first_names[key] for key in batch_keys]
        try:
            mapping = await llm.translate_batch(batch_names)
        except LLMError:
            now = now_iso()
            conn.executemany(
                "INSERT INTO translations(name_key, name_en, name_zh, source, updated_at, "
                "fail_count, last_attempt_at) VALUES (?, ?, NULL, 'llm', ?, 1, ?) "
                "ON CONFLICT(name_key) DO UPDATE SET source = 'llm', "
                "fail_count = translations.fail_count + 1, "
                "last_attempt_at = excluded.last_attempt_at",
                [(key, first_names[key], now, now) for key in batch_keys],
            )
            conn.commit()
            result["failed"] += len(batch_keys)
            continue
        now = now_iso()
        conn.executemany(
            "INSERT INTO translations(name_key, name_en, name_zh, source, updated_at, "
            "fail_count, last_attempt_at) VALUES (?, ?, ?, 'llm', ?, 0, ?) "
            "ON CONFLICT(name_key) DO UPDATE SET name_en = excluded.name_en, "
            "name_zh = excluded.name_zh, source = 'llm', updated_at = excluded.updated_at, "
            "fail_count = 0, last_attempt_at = excluded.last_attempt_at",
            [
                (key, first_names[key], mapping[name], now, now)
                for key, name in zip(batch_keys, batch_names)
            ],
        )
        conn.commit()
        result["translated"] += len(batch_keys)
    return result
