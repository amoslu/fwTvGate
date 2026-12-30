# 多源接入实现计划（Collect-IPTV + HerbertHe iptv-sources）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在现有 fwTvGate 中接入 Collect-IPTV 与 HerbertHe 中文 M3U 源，与 famelack 源跨源合并同名频道、过滤点播与 YouTube、统一探测并生成分组播放列表。

**Architecture:** 新增 `app/matching.py`（名称归一化）与 `app/m3u.py`（feed 定义、M3U 解析/过滤、`apply_m3u_feeds` 入库合并）；`channels` 增加 `source`/`group_title`/`canonical_key`，`channel_streams` 支持按来源标记的链接；M3U 新建频道挂在哨兵国家码 `m3u` 下、按 `group_title` 分组；famelack 频道优先作为同名合并目标；流水线并发抓 M3U feed 后串行入库，失败按源隔离。

**Tech Stack:** Python 3.12+、httpx、标准库 sqlite3 / `urllib.parse` / `unicodedata` / `hashlib` / `asyncio`、pytest + pytest-asyncio；Vue 3 + TypeScript。

**Spec:** `docs/superpowers/specs/2026-12-30-multi-source-m3u-design.md`

## Global Constraints

- 不新增运行依赖；不改播放列表 URL 格式；写播放列表仍原子替换。
- 时间戳统一走 `app/timeutil.py`（UTC ISO-8601 秒精度）；同步 SQLite（无 ORM）；每个写函数自行 commit。
- 测试命令 `uv run pytest`（1 条已知第三方 Starlette/httpx 弃用警告可接受）；前端验证 `cd admin-web && npm run build`；每个任务一次提交。
- 丢弃项：`sources.youtube`（famelack 忽略；M3U 中 YouTube 主机 URL 丢弃）、点播条目（`is_vod_entry`）、归一化后无有效名的条目（`filtered_invalid`）。
- M3U feed 定义：Collect 1 个（`collect` + `best_sorted.m3u`，raw 主 + jsDelivr 备）；HerbertHe 21 个中文列表（`herbert:<name>`，`m3u.ibert.me` 主 + `cdn.jsdelivr.net/gh/HerbertHe/iptv-sources@gh-pages/` 备），**不含** `o_all.m3u`、`all.m3u`。
- 匹配优先级：同类 key 下 famelack（启用国家、未软删除）优先于 m3u 频道；同类候选取 id 最小者；主键（`entry.name`）优先于显示名 key；未命中再按 `canonical_key` 复活已有 M3U 频道；仍无则新建。
- 读取侧去重：播放列表（含 `output_all_streams`）与 `/api/channels` 的流列表按 `streams.id` 去重，同一频道同一 URL 不重复输出。
- 哨兵国家 `code='m3u'`（`enabled=0`）必须从 `/api/countries` 隐藏、禁止通过 `PUT /api/countries` 启用；`?country=m3u` 返回空数组。
- 刷新终态：未捕获异常 → `failed`；famelack 元数据失败且没有任何 M3U feed 成功（含 `m3u_feeds=()`）→ `failed` 且跳过翻译/探测/播放列表重写；任一国家/feed 失败而其他来源成功 → `partial`；否则 `success`。
- `refresh_runs.summary` 新增 `m3u` 块：`{"feeds_ok","feeds_failed","entries","filtered_vod","filtered_youtube","filtered_invalid","created","merged","removed_channels","links_added"}`；旧记录无该键按可选处理。
- 改造不得破坏 famelack 现有国家筛选、geo-blocked 过滤、译文优先级、探测阈值、URL 全局去重行为。

## Review Focus

以下场景已在所属任务落成测试：

1. **同一 URL 经多个来源链接到同一频道**：`channel_streams` 允许多行（不同 source），但播放列表（含 `output_all_streams`）与 `/api/channels` 输出都只有一条。（Task 8、10）
2. **先由 M3U 创建的频道，后来 famelack 出现同名台**：M3U 条目要合并到 famelack 频道，把旧 M3U 频道的线路迁移过去并软删除旧频道，不留下重复台。（Task 5）
3. **某个 M3U feed 失败（500 / 缺 `#EXTM3U` 头）**：该 feed 上一轮的线路与频道保持不变，其他 feed 继续入库，整轮状态 `partial`。（Task 4、9）
4. **归一化后为空的台名（纯符号/emoji）**：被过滤并计入 `filtered_invalid`，不建频道、不触发 `sha1(None)` 崩溃、下一轮不重复建台。（Task 4、5）
5. **哨兵国家 `m3u` 下的频道**：国家 `enabled=0`，但这些频道仍会被探测、进入播放列表的 M3U 分组，且不出现在国家列表/国家筛选中。（Task 7、8、10）

---

### Task 1: 频道名归一化模块

**Files:**
- Create: `app/matching.py`
- Test: `tests/test_matching.py`

**Interfaces:**
- Produces:
  - `normalize_channel_name(name: str) -> str | None`：返回规范化 key；无效/空返回 `None`。规则见下。
  - `channel_keys(*names: str | None) -> set[str]`：对每个名字调用 `normalize_channel_name`，去空去重返回 set。
- 规则顺序：`unicodedata.normalize("NFKC", name)` → 繁体字转简体（模块内静态映射表，至少覆盖 `鳳→凤、資→资、訊→讯、視→视、臺→台、頻→频、綜→综、聞→闻、體→体、藝→艺、經→经、濟→济、樂→乐、電→电、廣→广、畫→画、劇→剧、紀→纪、錄→录、衛→卫、灣→湾、華→华、無→无、綫→线、線→线、東→东、亞→亚、歐→欧、際→际、國→国、龍→龙、麗→丽、財→财、網→网、導→导、鄉→乡、縣→县、區→区、蘇→苏、魯→鲁、遼→辽、寧→宁、貴→贵、雲→云、陝→陕、內→内`）→ `casefold()` → 反复去掉首尾的画质标记：括号标签 `[BD]/[HD]/[SD]/[4K]/[8K]/[FHD]/（1080P）/(720P)` 等，以及首尾独立或紧贴末尾的 `HD/SD/UHD/4K/8K/FHD/1080P/720P/540P/高清/超清/标清/蓝光/藍光/原画/流畅`（不区分大小写）→ 删除空白与标点 `[\s\-_/\\|·•.,，。、:：;；!！?？'"“”‘’()（）\[\]【】《》<>「」『』]+`（保留 `+`、`&`）→ 空串返回 `None`。

- [ ] **Step 1: 写失败测试**

`tests/test_matching.py`：

```python
import pytest
from app.matching import channel_keys, normalize_channel_name

@pytest.mark.parametrize("raw, expected", [
    ("CCTV-1", "cctv1"),
    ("CCTV1", "cctv1"),
    ("[BD]cctv1", "cctv1"),
    ("CCTV1 综合", "cctv1综合"),
    ("CCTV-1 综合", "cctv1综合"),
    ("TVB翡翠台 1080P", "tvb翡翠台"),
    ("翡翠台4K", "翡翠台"),
    ("翡翠台 HD", "翡翠台"),
    ("翡翠台高清", "翡翠台"),
    ("高清 翡翠台", "翡翠台"),
    ("鳳凰資訊 PhoenixTVNews", "凤凰资讯phoenixtvnews"),
    ("浙江新闻", "浙江新闻"),
    ("CCTV5+", "cctv5+"),
    ("CCTV+ 1", "cctv+1"),
    ("  ", None),
    ("🔴", None),
    ("---", None),
    ("", None),
])
def test_normalize_channel_name(raw, expected):
    assert normalize_channel_name(raw) == expected

def test_channel_keys_combines_and_dedupes():
    assert channel_keys(None, "", "CCTV-1", "央视一套", "CCTV1", "  ") == {"cctv1", "央视一套"}

def test_channel_keys_empty_when_all_invalid():
    assert channel_keys(None, "", "🔴") == set()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_matching.py -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'app.matching'`）

- [ ] **Step 3: 实现 `app/matching.py`**

关键点：`高清 翡翠台` 的“高清”是独立词时也要能去掉；`CCTV+ 1` 里的空格被删后得到 `cctv+1`；`翡翠台4K` 的 `4K` 紧贴尾部也要去掉；`CCTV1 综合` 中间的“综合”不能动。可用循环剥离首/尾正则（`re.IGNORECASE`），再一次性去标点。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_matching.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/matching.py tests/test_matching.py
git commit -m "feat: 频道名归一化（繁简、画质后缀、标点）"
```

---

### Task 2: 数据库 schema 迁移与哨兵国家

**Files:**
- Modify: `app/db.py`
- Modify: `tests/helpers.py`
- Test: `tests/test_db.py`

**Interfaces:**
- Produces:
  - `M3U_COUNTRY_CODE = "m3u"`。
  - `channels` 新列：`source TEXT NOT NULL DEFAULT 'famelack'`、`group_title TEXT`、`canonical_key TEXT`；索引 `idx_channels_source(source)`、唯一部分索引 `uq_channels_canonical_key ON channels(canonical_key) WHERE canonical_key IS NOT NULL`。
  - `channel_streams(channel_id, stream_id, source TEXT NOT NULL DEFAULT 'famelack', PRIMARY KEY (channel_id, stream_id, source))`。
  - `init_db(conn)` 幂等完成：新库建表（含新列/新主键）、旧库迁移（见步骤 3）、种子默认国家 `cn/hk/tw`、插入哨兵行 `countries(code='m3u', name_en='M3U', name_zh='M3U', enabled=0)`。
  - `tests/helpers.py`：`insert_channel(..., source="famelack", group_title=None, canonical_key=None)`；`insert_stream(..., source="famelack")`（链接写入/忽略时带上 source）。

- [ ] **Step 1: 写失败测试（追加到 `tests/test_db.py`）**

```python
import sqlite3
import pytest
from app import db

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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_db.py -v`
Expected: 新测试 FAIL（缺列/缺哨兵/迁移未实现）

- [ ] **Step 3: 实现 `app/db.py` 变更**

`SCHEMA` 中 `channels` 增加三列与两个索引，`channel_streams` 增加 `source` 列并改为三列主键。`init_db` 在 `executescript(SCHEMA)` 后调用私有 `_migrate(conn)`：
- `PRAGMA table_info(channels)` 缺 `source` 时逐列 `ALTER TABLE channels ADD COLUMN ...`（`source TEXT NOT NULL DEFAULT 'famelack'`、`group_title TEXT`、`canonical_key TEXT`），并 `CREATE INDEX IF NOT EXISTS` 两个索引（唯一部分索引语句同 SCHEMA）。
- `PRAGMA table_info(channel_streams)` 缺 `source` 时：`PRAGMA foreign_keys=OFF` → `CREATE TABLE channel_streams_new (channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE, stream_id INTEGER NOT NULL REFERENCES streams(id) ON DELETE CASCADE, source TEXT NOT NULL DEFAULT 'famelack', PRIMARY KEY (channel_id, stream_id, source))` → `INSERT INTO channel_streams_new(channel_id, stream_id, source) SELECT channel_id, stream_id, 'famelack' FROM channel_streams` → `DROP TABLE channel_streams` → `ALTER TABLE channel_streams_new RENAME TO channel_streams` → 重建 `idx_channel_streams_stream` → commit → `PRAGMA foreign_keys=ON`。
- 哨兵行：`INSERT OR IGNORE INTO countries(code, name_en, name_zh, enabled) VALUES ('m3u','M3U','M3U',0)`。
- 同步更新 `tests/helpers.py` 的 `insert_channel`/`insert_stream`（新关键字参数默认值保持向后兼容）。
- 同步更新受哨兵行影响的现有测试：
  - `tests/test_db.py` 的 `test_init_db_is_idempotent_and_seeds_defaults`：默认启用国家仍为 `cn/hk/tw`（enabled=1），`m3u` 存在且 `enabled=0`。
  - `tests/test_auth.py` 中 raw `SELECT COUNT(*) FROM countries` 断言 3 → 4（出现 5 处：`test_get_conn_dependency_opens_and_closes_connection` 及并发/async 路由测试）。
  - `tests/test_api_countries.py` 的 `_country_rows` 查询加 `WHERE code != 'm3u'`（其余 GET/PUT 断言保持不变）。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_db.py tests/test_ingest.py -v`，再 `uv run pytest -q`
Expected: 全部 PASS（现有测试因默认值保持通过）

- [ ] **Step 5: Commit**

```bash
git add app/db.py tests/helpers.py tests/test_db.py
git commit -m "feat: 频道来源字段、channel_streams 来源主键与旧库迁移"
```

---

### Task 3: Fetcher 文本抓取

**Files:**
- Modify: `app/fetcher.py`
- Test: `tests/test_fetcher.py`

**Interfaces:**
- Produces:
  - `async def fetch_text_from(self, bases: Sequence[str], path: str) -> str`：遍历 `bases`，每个基址最多 `retries+1` 次 `client.get(url, timeout=timeout)`；200 且 `resp.content.decode("utf-8")` 成功即返回文本；捕获 `httpx.HTTPError`、`UnicodeDecodeError`；失败后指数退避同现有规则；全部失败抛 `FetchError(f"failed to fetch {path}")`。
  - `async def fetch_text(self, path: str) -> str`：等价于 `fetch_text_from(self._bases, path)`。
  - 现有 `fetch_json` 行为保持不变（包括 200 非法 JSON 时重试/切备用）。

- [ ] **Step 1: 写失败测试（追加到 `tests/test_fetcher.py`）**

```python
async def test_fetch_text_retries_and_falls_back():
    calls = []
    def handler(req):
        calls.append(str(req.url))
        if "primary" in str(req.url):
            return httpx.Response(500)
        return httpx.Response(200, text="#EXTM3U\n")
    f = await fetcher_for(handler)
    text = await f.fetch_text_from(("http://primary/", "http://fallback/"), "list.m3u")
    assert text == "#EXTM3U\n"
    assert len([c for c in calls if "primary" in c]) == 3
    assert calls[-1] == "http://fallback/list.m3u"

async def test_fetch_text_invalid_utf8_tries_fallback():
    def handler(req):
        if "primary" in str(req.url):
            return httpx.Response(200, content=b"\xff\xfe\xfa")
        return httpx.Response(200, text="ok")
    f = await fetcher_for(handler)
    assert await f.fetch_text_from(("http://primary/", "http://fallback/"), "x.m3u") == "ok"

async def test_fetch_text_all_fail_raises_and_fetch_text_uses_instance_bases():
    def handler(req):
        if str(req.url) == "http://primary/inst.m3u":
            return httpx.Response(200, text="inst")
        return httpx.Response(404)
    f = await fetcher_for(handler)
    assert await f.fetch_text("inst.m3u") == "inst"
    f2 = await fetcher_for(handler, bases=("http://primary/",))
    with pytest.raises(FetchError):
        await f2.fetch_text("missing.m3u")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_fetcher.py -v`
Expected: FAIL（`AttributeError: 'Fetcher' object has no attribute 'fetch_text_from'`）

- [ ] **Step 3: 实现 `fetch_text_from` 与 `fetch_text`**

在 `Fetcher` 内新增；现有 `fetch_json` 可保持原样，不改变其非法 JSON 重试语义。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_fetcher.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/fetcher.py tests/test_fetcher.py
git commit -m "feat: Fetcher 支持文本抓取与多基址回退"
```

---

### Task 4: M3U 解析、过滤与 feed 定义

**Files:**
- Create: `app/m3u.py`（先放常量、解析、过滤）
- Test: `tests/test_m3u.py`

**Interfaces:**
- Produces:
  - `class M3UParseError(Exception)`
  - `@dataclass(frozen=True) class M3UEntry`: `name: str`、`display_name: str`、`group_title: str`、`language: str`、`url: str`
  - `@dataclass(frozen=True) class M3UFeed`: `feed_id: str`、`bases: tuple[str, ...]`、`path: str`
  - `COLLECT_FEEDS`、`HERBERT_FEEDS`、`DEFAULT_M3U_FEEDS = COLLECT_FEEDS + HERBERT_FEEDS`（顺序：collect 在前，21 个 Herbert 列表按名字升序）。
  - `parse_m3u(text: str) -> list[M3UEntry]`
  - `is_youtube_url(url: str) -> bool`
  - `is_vod_entry(entry: M3UEntry) -> bool`
  - `entry_match_keys(entry: M3UEntry) -> list[str]`：`[normalize(name), normalize(display_name)]` 去空去重保序（依赖 Task 1 `normalize_channel_name`）。
- 常量值：
  - Collect：`feed_id="collect"`，bases `("https://raw.githubusercontent.com/zilong7728/Collect-IPTV/refs/heads/main/", "https://cdn.jsdelivr.net/gh/zilong7728/Collect-IPTV@main/")`，path `"best_sorted.m3u"`。
  - Herbert：bases `("https://m3u.ibert.me/", "https://cdn.jsdelivr.net/gh/HerbertHe/iptv-sources@gh-pages/")`；列表名（21 个）：`cn, cn_c, cn_n, cn_p, cymz6_lives, fmml_index, fmml_ipv6, fmml_itv, j_home, j_iptv, o_cn, o_s_cn, o_s_cn_112114, o_s_cn_cctv, o_s_cn_cgtn, q_bj_iptv_mobile, q_bj_iptv_mobile_m, q_bj_iptv_unicom, q_bj_iptv_unicom_m, y_g, ycl_iptv`；`feed_id=f"herbert:{name}"`，`path=f"{name}.m3u"`。

- [ ] **Step 1: 写失败测试**

`tests/test_m3u.py`：

```python
import pytest
from app.m3u import (
    DEFAULT_M3U_FEEDS, HERBERT_FEEDS, M3UEntry, M3UParseError,
    entry_match_keys, is_vod_entry, is_youtube_url, parse_m3u,
)

SAMPLE = (
    '\ufeff#EXTM3U x-tvg-url="x"\n'
    '#EXTINF:-1 tvg-name="CCTV1" group-title="央视高清" tvg-language="国语",CCTV-1 综合\n'
    'http://live.test/1.m3u8\n'
    "#EXTINF:-1 group-title='港澳台频道',TVB翡翠台 1080P\n"
    "https://live.test/2.m3u8\n"
    '#EXTINF:-1 tvg-name="No URL",X\n\n'
    "#EXTINF:-1 tvg-name=\"Bad URL\",Y\nrtmp://live.test/x\n"
    "#EXTGRP:其他频道\n"
    '#EXTINF:-1 tvg-name="Grp",Z\n'
    "http://live.test/3.m3u8\n"
)

def test_parse_m3u_fields_and_edge_cases():
    entries = parse_m3u(SAMPLE)
    assert [(e.name, e.display_name, e.group_title, e.language, e.url) for e in entries] == [
        ("CCTV1", "CCTV-1 综合", "央视高清", "国语", "http://live.test/1.m3u8"),
        ("TVB翡翠台 1080P", "TVB翡翠台 1080P", "港澳台频道", "", "https://live.test/2.m3u8"),
        ("Grp", "Z", "其他频道", "", "http://live.test/3.m3u8"),
    ]

def test_parse_m3u_requires_header():
    with pytest.raises(M3UParseError):
        parse_m3u("<html>oops</html>")

def test_youtube_hosts():
    for url in (
        "https://www.youtube.com/watch?v=x",
        "https://youtu.be/x",
        "https://youtube-nocookie.com/embed/x",
        "HTTP://YOUTUBE.COM/watch?v=x",
    ):
        assert is_youtube_url(url) is True
    assert is_youtube_url("http://[bad-ipv6]/x") is False
    assert is_youtube_url("https://example.com/youtube.com/watch") is False

def _e(name, url, group="其他频道"):
    return M3UEntry(name=name, display_name=name, group_title=group, language="", url=url)

@pytest.mark.parametrize("entry", [
    _e("1993年春晚", "http://a/1.m3u8"),
    _e("春晚2024", "http://a/2.m3u8"),
    _e("某剧合集", "http://a/3.m3u8"),
    _e("某剧 完整版", "http://a/4.m3u8"),
    _e("古代剧", "https://cdn.test/vod/clip.mp4"),
    _e("直播回放", "https://cdn.test/record/abc.m3u8"),
    _e("三国演义", "https://live.metshop.top/huya/11602081"),
    _e("狂飙", "https://live.metshop.top/yy/1355142167"),
])
def test_vod_entries(entry):
    assert is_vod_entry(entry) is True

@pytest.mark.parametrize("entry", [
    _e("环球电视", "http://utv1.hqtvzb.com:9999/hls/world.m3u8"),
    _e("CCTV5+", "http://a/cctv5plus.m3u8"),
    _e("凤凰资讯", "http://43.152.224.209/qctv.fengshows.cn/live/0701pin72.flv"),
    _e("某直播", "https://live.metshop.top/huya/11602081", group="央视频道"),
    _e("CCTV13", "http://a/cctv13.m3u8"),
])
def test_live_entries_not_vod(entry):
    assert is_vod_entry(entry) is False

def test_entry_match_keys_order_and_dedupe():
    e = M3UEntry(name="[BD]cctv1", display_name="CCTV1", group_title="", language="", url="http://x")
    assert entry_match_keys(e) == ["cctv1"]
    e2 = M3UEntry(name="", display_name="🔴", group_title="", language="", url="http://x")
    assert entry_match_keys(e2) == []

def test_feed_definitions():
    assert len(HERBERT_FEEDS) == 21
    assert [f.feed_id for f in DEFAULT_M3U_FEEDS][:2] == ["collect", "herbert:cn"]
    ids = {f.feed_id for f in DEFAULT_M3U_FEEDS}
    assert "herbert:o_all" not in ids and "herbert:all" not in ids
    collect = DEFAULT_M3U_FEEDS[0]
    assert collect.path == "best_sorted.m3u"
    assert collect.bases[0].startswith("https://raw.githubusercontent.com/zilong7728/Collect-IPTV/")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_m3u.py -v`
Expected: FAIL（`ModuleNotFoundError: app.m3u`）

- [ ] **Step 3: 实现 `app/m3u.py` 的常量、`parse_m3u`、`is_youtube_url`、`is_vod_entry`、`entry_match_keys`**

解析用逐行状态机：剥 BOM/前后空白后必须以 `#EXTM3U` 开头；`#EXTINF:` 行按属性正则提取 `tvg-name`/`group-title`/`tvg-language`（引号可选），显示名取最后一个逗号后文本（`rsplit(",", 1)`）；`#EXTGRP:` 记为后续条目的 group 兜底；下一条非空非 `#` 行若以 `http://`/`https://` 开头则产出条目，否则丢弃待定条目；没有待定 `#EXTINF` 的 URL 忽略。`name = tvg-name.strip() or display_name`；`name`/`display_name` 都空则跳过。
`is_vod_entry` 规则：名（`name` 或 `display_name`）含 `春晚` / 匹配 `^\s*(19|20)\d{2}\s*年` / 含 `合集`、`回放`、`完整版`、`全集`；URL path（小写、去 query）以 `.mp4/.mkv/.avi/.mov` 结尾或含 `/record/`；或 `group_title == "其他频道"` 且 path 匹配 `/(huya|yy)/\d+`。`is_youtube_url` 用 `urlparse` 捕获 `ValueError`，scheme 为 http/https 且 hostname 小写属于 `youtube.com/www.youtube.com/m.youtube.com/youtu.be/youtube-nocookie.com/www.youtube-nocookie.com`。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_m3u.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/m3u.py tests/test_m3u.py
git commit -m "feat: M3U 解析、点播/YouTube 过滤与 feed 定义"
```

---

### Task 5: M3U 入库与跨源合并

**Files:**
- Modify: `app/m3u.py`
- Test: `tests/test_m3u_ingest.py`

**Interfaces:**
- Consumes: `app.matching.channel_keys`、`app.m3u.normalize_channel_name`（经 `entry_match_keys`）、Task 2 的 schema（`channels.source/group_title/canonical_key`、`channel_streams.source`、哨兵国家 `m3u`）。
- Produces:
  - `@dataclass class M3UIngestResult`: `feeds_ok: int = 0`、`entries: int = 0`、`filtered_vod: int = 0`、`filtered_youtube: int = 0`、`filtered_invalid: int = 0`、`created: int = 0`、`merged: int = 0`、`removed_channels: int = 0`、`links_added: int = 0`。
  - `apply_m3u_feeds(conn: sqlite3.Connection, feed_entries: Sequence[tuple[str, Sequence[M3UEntry]]], *, now: str) -> M3UIngestResult`：行为与统计口径见设计 §7.4（匹配优先级、迁移并软删除重复 M3U 频道、过滤计数、每 feed 清理、孤儿软删除、`canonical_key` 唯一、流全局去重）；结束 `conn.commit()`。

- [ ] **Step 1: 写失败测试**

`tests/test_m3u_ingest.py`（用 `tests/helpers.py` 的 `insert_country`/`insert_channel`/`insert_stream` 构造数据；`conn` fixture 来自 conftest）：

```python
from app.m3u import M3UEntry, apply_m3u_feeds
from tests.helpers import insert_channel, insert_country

def e(name, url, group="央视频道", display=None):
    return M3UEntry(name=name, display_name=display or name, group_title=group, language="", url=url)

def test_merge_into_famelack_by_name_keys_and_create_m3u_channel(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    fam = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="央视一套",
                         source="famelack")
    res = apply_m3u_feeds(conn, [("collect", [
        e("CCTV1", "http://a/cctv1.m3u8"),
        e("央视一套", "http://a/cctv1b.m3u8"),
        e("新台", "http://a/new.m3u8", group="港澳台频道"),
    ])], now="2026-03-01T00:00:00+00:00")
    assert (res.created, res.merged, res.links_added) == (1, 2, 3)
    rows = conn.execute("SELECT channel_id, source FROM channel_streams ORDER BY stream_id").fetchall()
    assert [(r["channel_id"], r["source"]) for r in rows] == [(fam, "collect"), (fam, "collect"), (rows[2]["channel_id"], "collect")]
    new = conn.execute("SELECT * FROM channels WHERE id = ?", (rows[2]["channel_id"],)).fetchone()
    assert (new["country"], new["source"], new["group_title"], new["canonical_key"]) == ("m3u", "m3u", "港澳台频道", "新台")
    assert new["name_en"] == new["name_zh"] == "新台" and new["translation_source"] == "none"
    assert new["nanoid"].startswith("m3u:") and len(new["nanoid"]) == 20
    assert conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] == 2

def test_famelack_precedence_migrates_and_retires_m3u_channel(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    res = apply_m3u_feeds(conn, [("collect", [e("CCTV1", "http://a/x.m3u8")])], now="T1")
    m3u_id = conn.execute("SELECT id FROM channels WHERE source='m3u'").fetchone()["id"]
    fam = insert_channel(conn, nanoid="n1", country="cn", name_en="CCTV-1", name_zh="CCTV-1", source="famelack")
    res2 = apply_m3u_feeds(conn, [("collect", [e("CCTV1", "http://a/x.m3u8")])], now="T2")
    assert res2.merged == 1 and res2.created == 0
    assert conn.execute("SELECT removed_at FROM channels WHERE id=?", (m3u_id,)).fetchone()["removed_at"] == "T2"
    link = conn.execute("SELECT channel_id, source FROM channel_streams WHERE stream_id=1").fetchone()
    assert (link["channel_id"], link["source"]) == (fam, "collect")

def test_duplicate_name_across_feeds_shares_channel_and_dedupes_links(conn):
    res = apply_m3u_feeds(conn, [("collect", [e("Test TV", "http://a/t.m3u8")]),
                                 ("herbert:cn", [e("Test TV", "http://a/t.m3u8")])], now="T")
    assert res.created == 1 and res.merged == 1
    assert conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM channel_streams").fetchone()[0] == 2
    pairs = conn.execute("SELECT channel_id, source FROM channel_streams ORDER BY source").fetchall()
    assert [p["source"] for p in pairs] == ["collect", "herbert:cn"]

def test_per_feed_pruning_and_soft_delete(conn):
    apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a.m3u8"), e("B", "http://a/b.m3u8")]),
                           ("herbert:cn", [e("A", "http://a/extra.m3u8")])], now="T1")
    res = apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a.m3u8")])], now="T2")
    assert res.removed_channels == 1
    b = conn.execute("SELECT removed_at FROM channels WHERE name_en='B'").fetchone()
    assert b["removed_at"] == "T2"
    assert conn.execute("SELECT removed_at FROM channels WHERE name_en='A'").fetchone()["removed_at"] is None
    urls = {r["url"] for r in conn.execute("SELECT s.url FROM channel_streams cs JOIN streams s ON s.id=cs.stream_id")}
    assert urls == {"http://a/a.m3u8", "http://a/extra.m3u8"}

def test_reappear_clears_removed_at(conn):
    apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a.m3u8")])], now="T1")
    apply_m3u_feeds(conn, [("collect", [])], now="T2")
    row = conn.execute("SELECT removed_at FROM channels WHERE name_en='A'").fetchone()
    assert row["removed_at"] == "T2"
    apply_m3u_feeds(conn, [("collect", [e("A", "http://a/a2.m3u8", group="其它")])], now="T3")
    row = conn.execute("SELECT removed_at, group_title FROM channels WHERE name_en='A'").fetchone()
    assert row["removed_at"] is None

def test_filters_and_invalid_names(conn):
    res = apply_m3u_feeds(conn, [("collect", [
        e("春晚2024", "http://a/f.m3u8"),
        e("YT", "https://www.youtube.com/watch?v=x"),
        e("🔴", "http://a/sym.m3u8"),
    ])], now="T")
    assert (res.entries, res.filtered_vod, res.filtered_youtube, res.filtered_invalid) == (3, 1, 1, 1)
    assert conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM streams").fetchone()[0] == 0
```

（测试中的 `T1/T2/T3` 可用 `"2026-03-01T00:00:00+00:00"` 之类合法时间串。）

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_m3u_ingest.py -v`
Expected: FAIL（`ImportError: cannot import name 'apply_m3u_feeds'`）

- [ ] **Step 3: 实现 `apply_m3u_feeds` 与 `M3UIngestResult`**

严格按设计 §7.4：
- 一次加载候选频道（`source='m3u'` 未删 + `source='famelack'` 且 country enabled 未删）建立 `famelack_index`/`m3u_index`（`key -> [id,...]`），另加载所有 `source='m3u'` 频道的 `canonical_key -> [id,...]`（含已软删除，用于复活，按 id 升序）。
- 逐 feed、逐条目：过滤 YouTube → VOD → `entry_match_keys` 为空 → `filtered_*` 计数并跳过。按 Global Constraints 的匹配优先级解析目标频道；命中已存在的频道计入 `merged`，新建计入 `created`。命中 famelack 时把同 key 下仍存活的 m3u 频道线路迁移到 famelack 频道（按原 `source` 复制、`INSERT OR IGNORE`）并删除旧链接、写 `removed_at=now`、计入 `removed_channels`、从索引移除。
- 流按 `sha256(url)` 全局去重；链接 `(channel_id, stream_id, feed_id)`；每个 feed 处理完删除该 feed 不在本次集合的旧链接；全部结束后把无任何链接的存活 m3u 频道写 `removed_at=now`；`links_added` 统计实际插入的链接行；最后 `conn.commit()`。
- 已有 M3U 频道更新：`last_seen_at=now`、`removed_at=NULL`、空 `group_title` 补 `entry.group_title or "其它"`、仅当 `translation_source='none' AND name_zh_manual IS NULL` 时更新 `name_en/name_zh=entry.name`；更新后同步刷新该频道在 `m3u_index` 的 key。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_m3u_ingest.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/m3u.py tests/test_m3u_ingest.py
git commit -m "feat: M3U 入库、跨源同名合并与按源清理"
```

---

### Task 6: famelack 链接来源标记

**Files:**
- Modify: `app/pipeline.py`（`_sync_channel_streams`、`apply_country_channels`）
- Test: `tests/test_ingest.py`

**Interfaces:**
- `_sync_channel_streams(conn, channel_id, urls, *, source: str = "famelack") -> None`：插入链接带 `source`；清理旧链接时只删 `channel_id=? AND source=? AND stream_id NOT IN (...)`（无 url 时删 `channel_id=? AND source=?`）；不触碰其他来源的链接。
- `apply_country_channels` 调用保持默认 `source="famelack"`。

- [ ] **Step 1: 写失败测试（追加到 `tests/test_ingest.py`）**

```python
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
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_ingest.py -v`
Run 前先确认失败原因：当前 `_sync_channel_streams` 删除链接不带 `source`，会把 `http://m3u/only` 的 collect 链接删掉。
Expected: 新测试 FAIL

- [ ] **Step 3: 修改 `app/pipeline.py` 的 `_sync_channel_streams`**

加入 `source="famelack"` 参数：INSERT 带 source；DELETE 带 `AND source=?`；其余不变。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_ingest.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/pipeline.py tests/test_ingest.py
git commit -m "feat: famelack 线路写入与清理按来源隔离"
```

---

### Task 7: 探测选流纳入 M3U 频道

**Files:**
- Modify: `app/prober.py`（`select_stream_ids_for_probe`）
- Test: `tests/test_prober.py`

**Interfaces:**
- `select_stream_ids_for_probe(conn, *, ttl_hours, now=None) -> list[int]`：频道条件由 `co.enabled = 1` 改为 `(c.source = 'm3u' OR co.enabled = 1)`；其余（`s.disabled=0`、`c.removed_at IS NULL`、TTL 边界严格 `<`、按 id 升序）不变。

- [ ] **Step 1: 写失败测试（追加到 `tests/test_prober.py`）**

```python
def test_select_includes_m3u_channel_even_though_sentinel_country_disabled(conn):
    conn.execute("INSERT INTO countries(code, name_en, name_zh, enabled) VALUES ('m3u','M3U','M3U',0)")
    conn.execute("INSERT INTO countries(code, name_en, name_zh, enabled) VALUES ('us','US','美国',0)")
    m3u_ch = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="台", source="m3u",
                            canonical_key="台", group_title="央视频道")
    us_ch = insert_channel(conn, nanoid="u1", country="us", name_en="US TV", source="famelack")
    s1 = insert_stream(conn, "http://m3u/1.m3u8", channel_id=m3u_ch)
    s2 = insert_stream(conn, "http://us/1.m3u8", channel_id=us_ch)
    assert select_stream_ids_for_probe(conn, ttl_hours=6, now="2026-01-01T06:00:00+00:00") == [s1]
    assert s2 not in select_stream_ids_for_probe(conn, ttl_hours=6, now="2026-01-01T06:00:00+00:00")
```

（`insert_channel` 的 `source`/`canonical_key`/`group_title` 参数由 Task 2 添加。）

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_prober.py -v`
Expected: 新测试 FAIL（返回空列表）

- [ ] **Step 3: 修改 `app/prober.py` 的 SQL**

`WHERE s.disabled = 0 AND c.removed_at IS NULL AND (c.source = 'm3u' OR co.enabled = 1) AND (s.last_checked_at IS NULL OR s.last_checked_at < ?)`。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_prober.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/prober.py tests/test_prober.py
git commit -m "feat: 探测选流覆盖 M3U 哨兵国家频道"
```

---

### Task 8: 播放列表多分组生成与读取侧去重

**Files:**
- Modify: `app/playlist.py`
- Test: `tests/test_playlist.py`

**Interfaces:**
- `build_playlist(conn, *, country_code, exclude_geo_blocked, output_all_streams) -> str | None`：
  - 国家分组只含 `source='famelack'` 且 `country=code`、`removed_at IS NULL`、`disabled=0`、（geo 过滤）、`ORDER BY name_en COLLATE NOCASE, id`；`group-title` 为国家中文名（不变）。
  - 当 `country_code is None` 时在国家分组之后追加 M3U 分组：取 `source='m3u' AND removed_at IS NULL AND disabled=0`（geo 过滤同样生效）的频道按 `COALESCE(NULLIF(TRIM(group_title),''),'其它')` 分组，分组名按字典序 `ORDER BY`；组内频道 `ORDER BY name_en COLLATE NOCASE, id`；`group-title` = 分组名；`tvg-language` 按现有 `_first_language`（M3U 频道 `languages=[]` 自然省略）。
  - `country_code` 非空时行为不变（未知/未启用/`m3u` 返回 `None`）。
  - `_stream_urls` 读取侧去重：同一频道同一 `streams.id` 只返回一次（多来源链接不重复），排序与过滤条件不变（`s.disabled=0 AND s.ever_ok=1 AND s.status='ok'`，`latency_ms IS NULL, latency_ms ASC, last_ok_at DESC, s.id ASC`；`all_streams=False` 取第一条）。

- [ ] **Step 1: 写失败测试（追加到 `tests/test_playlist.py`）**

```python
def test_m3u_groups_appended_after_countries_and_use_group_title(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    fam = insert_channel(conn, nanoid="f1", country="cn", name_en="A TV", name_zh="甲台", languages=["zho"])
    insert_stream(conn, "http://f/a.m3u8", channel_id=fam, status="ok", ever_ok=1, latency_ms=10)
    c1 = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="B TV", name_zh="B TV",
                        source="m3u", canonical_key="btv", group_title="央视频道")
    insert_stream(conn, "http://m/b.m3u8", channel_id=c1, status="ok", ever_ok=1, latency_ms=5)
    c2 = insert_channel(conn, nanoid="m3u:2", country="m3u", name_en="C TV", name_zh="C TV",
                        source="m3u", canonical_key="ctv", group_title=None)
    insert_stream(conn, "http://m/c.m3u8", channel_id=c2, status="ok", ever_ok=1, latency_ms=5)
    out = build_playlist(conn, country_code=None, exclude_geo_blocked=True, output_all_streams=False)
    groups = [l.split('group-title="')[1].split('"')[0] for l in out.splitlines() if l.startswith("#EXTINF")]
    assert groups == ["中国", "央视频道", "其它"]

def test_m3u_only_accessible_via_playlist_and_country_route_returns_none(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    c1 = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="B", name_zh="B",
                        source="m3u", canonical_key="b", group_title="央视频道")
    insert_stream(conn, "http://m/b.m3u8", channel_id=c1, status="ok", ever_ok=1, latency_ms=5)
    assert build_playlist(conn, country_code="m3u", exclude_geo_blocked=True, output_all_streams=False) is None
    assert build_playlist(conn, country_code="cn", exclude_geo_blocked=True, output_all_streams=False) == "#EXTM3U\n"

def test_shared_stream_linked_by_two_sources_emitted_once(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    ch = insert_channel(conn, nanoid="f1", country="cn", name_en="A", name_zh="A")
    sid = insert_stream(conn, "http://a/1.m3u8", channel_id=ch, status="ok", ever_ok=1, latency_ms=10)
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id, source) VALUES (?,?, 'collect')", (ch, sid))
    conn.commit()
    out = build_playlist(conn, country_code=None, exclude_geo_blocked=True, output_all_streams=True)
    assert out.count("http://a/1.m3u8") == 1

def test_merged_famelack_channel_uses_best_stream_across_sources(conn):
    insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
    ch = insert_channel(conn, nanoid="f1", country="cn", name_en="A", name_zh="A")
    insert_stream(conn, "http://f/slow.m3u8", channel_id=ch, status="ok", ever_ok=1, latency_ms=500)
    fast = insert_stream(conn, "http://m/fast.m3u8", status="ok", ever_ok=1, latency_ms=50)
    conn.execute("INSERT INTO channel_streams(channel_id, stream_id, source) VALUES (?,?, 'collect')", (ch, fast))
    conn.commit()
    out = build_playlist(conn, country_code=None, exclude_geo_blocked=True, output_all_streams=False)
    assert "http://m/fast.m3u8" in out and "http://f/slow.m3u8" not in out
    assert out.count("#EXTINF") == 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_playlist.py -v`
Expected: 新测试 FAIL（M3U 频道不出现/链接重复/选流错误）

- [ ] **Step 3: 实现 `app/playlist.py` 变更**

抽 `_render_group(lines, channels, group_title, output_all_streams)` 供国家分组与 M3U 分组共用；`_channels` 增加 `AND source='famelack'`；新增 `_m3u_groups(conn, exclude_geo_blocked)` 与 `_m3u_channels(conn, group_title, exclude_geo_blocked)`；`_stream_urls` 改为先 `SELECT DISTINCT stream_id`（按 `channel_id`）再取 `streams` 排序，或等价 `GROUP BY s.id` 写法，确保不重复。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_playlist.py -v`
Expected: 全部 PASS（现有单地区/国家分组测试仍通过）

- [ ] **Step 5: Commit**

```bash
git add app/playlist.py tests/test_playlist.py
git commit -m "feat: 播放列表支持 M3U 分组与多来源线路去重"
```

---

### Task 9: 刷新流水线接入 M3U

**Files:**
- Modify: `app/pipeline.py`
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `app.m3u.{M3UFeed, M3UParseError, DEFAULT_M3U_FEEDS, parse_m3u, apply_m3u_feeds}`、`Fetcher.fetch_text_from`、Task 6/7/8 的行为。
- Produces: `run_refresh_pipeline(..., m3u_feeds: Sequence[M3UFeed] = DEFAULT_M3U_FEEDS)`；新摘要 `"m3u"` 块（键见 Global Constraints）；终态规则见 Global Constraints；`PipelineHarness` 增加 `m3u_feeds` 参数（默认 `()`）与 M3U 路由支持。

- [ ] **Step 1: 更新现有测试并写新测试**

`tests/test_pipeline.py`：
- `PipelineHarness.__init__` 增加 `m3u_feeds=()`，`run()` 传 `m3u_feeds=self.m3u_feeds`；新增 `m3u_payloads: dict[str, str]`（按 `request.url.path` 返回文本，例如 `"/collect.m3u"`）；`_fetch_handler` 在路径未命中时先查 `m3u_payloads`，命中返回 200 文本；否则仍返回 404。
- 现有 `test_full_run_ingest_translate_probe_and_playlist` 的 `set(summary)` 断言加入 `"m3u"`；其余断言不变（默认 `m3u_feeds=()` 不触发 M3U）。
- 新增测试：

```python
async def test_collect_feed_merges_creates_filters_and_plays(tmp_path):
    from app.m3u import M3UFeed
    m3u_text = (
        "#EXTM3U\n"
        '#EXTINF:-1 tvg-name="CCTV1" group-title="央视频道",CCTV-1\n'
        "http://streams.test/m3u-cctv1.m3u8\n"
        '#EXTINF:-1 tvg-name="NEWTV" group-title="港澳台频道",NEWTV\n'
        "http://streams.test/m3u-newtv.m3u8\n"
        '#EXTINF:-1 tvg-name="CNY2024" group-title="其他频道",春晚2024\n'
        "http://streams.test/vod.mp4\n"
        '#EXTINF:-1 tvg-name="YT" group-title="其他频道",YT\n'
        "https://www.youtube.com/watch?v=x\n"
        '#EXTINF:-1 tvg-name="🔴" group-title="其他频道",🔴\n'
        "http://streams.test/sym.m3u8\n"
    )
    h = PipelineHarness(
        tmp_path,
        streams={CCTV_STREAM: "#EXTM3U\n", ALPHA_STREAM: "#EXTM3U\n",
                 "http://streams.test/m3u-cctv1.m3u8": "#EXTM3U\n",
                 "http://streams.test/m3u-newtv.m3u8": "#EXTM3U\n"},
        m3u_feeds=(M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),),
    )
    h.m3u_payloads = {"/collect.m3u": m3u_text}
    summary = await h.run(trigger="manual")
    assert summary["status"] == "success"
    assert summary["m3u"]["feeds_ok"] == 1 and summary["m3u"]["feeds_failed"] == []
    assert summary["m3u"]["entries"] == 5
    assert (summary["m3u"]["filtered_vod"], summary["m3u"]["filtered_youtube"], summary["m3u"]["filtered_invalid"]) == (1, 1, 1)
    assert (summary["m3u"]["created"], summary["m3u"]["merged"]) == (1, 1)
    # CCTV-1 频道合并了 famelack 与 collect 两条线路
    cctv = h.query_one("SELECT id FROM channels WHERE name_en='CCTV-1'")
    assert h.query("SELECT COUNT(*) c FROM channel_streams WHERE channel_id=?", (cctv["id"],))[0]["c"] == 2
    playlist = h.playlist_path().read_text(encoding="utf-8")
    assert "group-title=\"中国\"" in playlist and "group-title=\"港澳台频道\"" in playlist
    assert "http://streams.test/m3u-newtv.m3u8" in playlist
    assert "春晚2024" not in playlist and "youtube" not in playlist

async def test_metadata_failure_with_m3u_success_is_partial_and_updates_playlist(tmp_path):
    from app.m3u import M3UFeed
    h = PipelineHarness(
        tmp_path,
        streams={"http://streams.test/m3u-newtv.m3u8": "#EXTM3U\n"},
        m3u_feeds=(M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),),
    )
    await h.run()
    h.metadata_status = 500
    h.m3u_payloads = {"/collect.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="NEWTV" group-title="港澳台频道",NEWTV\nhttp://streams.test/m3u-newtv.m3u8\n'}
    summary = await h.run()
    assert summary["status"] == "partial"
    assert summary["m3u"]["feeds_ok"] == 1
    assert "港澳台频道" in h.playlist_path().read_text(encoding="utf-8")

async def test_feed_failure_keeps_old_links_and_marks_partial(tmp_path):
    from app.m3u import M3UFeed
    feeds = (M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),
             M3UFeed("herbert:cn", ("http://upstream.test/",), "herbert-cn.m3u"))
    h = PipelineHarness(
        tmp_path,
        streams={"http://streams.test/a.m3u8": "#EXTM3U\n", "http://streams.test/b.m3u8": "#EXTM3U\n"},
        m3u_feeds=feeds,
    )
    h.m3u_payloads = {
        "/collect.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="A" group-title="央视频道",A\nhttp://streams.test/a.m3u8\n',
        "/herbert-cn.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="B" group-title="其它",B\nhttp://streams.test/b.m3u8\n',
    }
    await h.run()
    # 第二轮 collect 500，herbert 正常空列表；A 的旧线路必须保留
    h.m3u_payloads = {"/herbert-cn.m3u": "#EXTM3U\n"}
    orig = h._fetch_handler
    def handler(req):
        if req.url.path == "/collect.m3u":
            return httpx.Response(500)
        return orig(req)
    h._fetch_client = make_client(handler)
    h.fetcher = Fetcher(("http://upstream.test/",), h._fetch_client, retries=2, backoff_seconds=0)
    summary = await h.run()
    assert summary["status"] == "partial"
    assert summary["m3u"]["feeds_failed"] == ["collect"]
    assert h.query("SELECT removed_at FROM channels WHERE name_en='A'")[0]["removed_at"] is None
    assert h.query("SELECT removed_at FROM channels WHERE name_en='B'")[0]["removed_at"] is not None

async def test_m3u_channel_names_not_sent_to_llm(tmp_path):
    from app.m3u import M3UFeed
    sent_names = []
    def llm_handler(request):
        body = json.loads(request.content)
        sent_names.extend(json.loads(body["messages"][1]["content"]))
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})
    llm = LlmClient("http://llm.test/v1", "key", "model-x", make_client(llm_handler))
    h = PipelineHarness(
        tmp_path,
        countries_payload={"cn": [channel("zeta", "Zeta TV", "http://streams.test/z.m3u8")]},
        metadata={"CN": {"country": "China", "channelCount": 1}},
        streams={"http://streams.test/z.m3u8": "#EXTM3U\n", "http://streams.test/m.m3u8": "#EXTM3U\n"},
        m3u_feeds=(M3UFeed("collect", ("http://upstream.test/",), "collect.m3u"),),
    )
    h.m3u_payloads = {"/collect.m3u": '#EXTM3U\n#EXTINF:-1 tvg-name="OnlyM3U" group-title="央视频道",OnlyM3U\nhttp://streams.test/m.m3u8\n'}
    summary = await h.run(llm=llm)
    assert summary["status"] == "success"
    assert sent_names == ["Zeta TV"]
```

（LLM 返回 `{}` 会因 key 不匹配记一次失败，不影响状态；关键是 `OnlyM3U` 从未进入 LLM 请求。）

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_pipeline.py -v`
Expected: 新测试 FAIL（`m3u_feeds` 参数不存在等）

- [ ] **Step 3: 修改 `app/pipeline.py`**

1. 签名增加 `m3u_feeds: Sequence[M3UFeed] = DEFAULT_M3U_FEEDS`。
2. 元数据段包 `try/except (FetchError, InvalidPayloadError)`：失败时 `famelack_failed = True`、`errors.append(f"famelack metadata: {type(exc).__name__}: {exc}")`，跳过国家 upsert 与国家拉取；否则按原逻辑。
3. 并发抓取 M3U：`asyncio.Semaphore(8)`，对 `m3u_feeds` 保序 `gather` 调 `fetcher.fetch_text_from(feed.bases, feed.path)`；逐 feed 处理结果：抓取失败或 `parse_m3u` 抛 `M3UParseError` → `errors.append(f"m3u feed {feed.feed_id}: ...")`、`feeds_failed.append(feed.feed_id)`、保留旧数据；成功则收集 `(feed.feed_id, entries)`。若 `m3u_feeds` 为空跳过且不记失败。成功 parse 的 feed 交给 `apply_m3u_feeds(conn, feed_entries, now=now_str)`（仅当 `feed_entries` 非空）；把结果的 `feeds_ok` 与各计数填入 `m3u_summary`，`feeds_failed` 填入摘要。
4. `famelack_failed and not feed_entries`（注意 `m3u_feeds=()` 时也为真）→ `status = "failed"`，跳过翻译/探测/播放列表生成（`playlist_bytes` 保持 0），其余照旧写摘要；否则继续：
   - 待翻译查询加 `AND ch.source = 'famelack'`；
   - 探测选流（prober 已改）；
   - 生成播放列表；
   - `status = "partial" if (famelack_failed or countries_failed or m3u_summary["feeds_failed"]) else "success"`。
5. `summary"` 增加 `"m3u": m3u_summary`（默认零值 + 空列表 `feeds_failed`）。
6. 注意：famelack 元数据失败时 `countries_fetched=0`、`countries_failed=[]`、`ingest` 零值。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_pipeline.py -v`，然后 `uv run pytest -q`
Expected: 全部 PASS（现有 metadata 失败测试在 `m3u_feeds=()` 下仍为 `failed` 且旧播放列表不动）

- [ ] **Step 5: Commit**

```bash
git add app/pipeline.py tests/test_pipeline.py
git commit -m "feat: 刷新流水线接入 M3U 源与来源级失败隔离"
```

---

### Task 10: 管理 API（哨兵隐藏、频道字段/筛选、分组端点）

**Files:**
- Modify: `app/api/countries.py`、`app/api/channels.py`、`app/main.py`
- Test: `tests/test_api_countries.py`、`tests/test_api_channels.py`、`tests/test_api_playlist.py`

**Interfaces:**
- `GET /api/countries` 与 `PUT /api/countries` 的返回排除 `code='m3u'`；`PUT` 传入 `m3u` → 400 unknown。
- Channel JSON 增加 `"source"`、`"group_title"`；`streams` 按 `streams.id` 去重。
- `GET /api/channels` 新增 `source`（`famelack`/`m3u`，非法 400）与 `group`（精确匹配 M3U 频道的有效分组名 `COALESCE(NULLIF(TRIM(group_title),''),'其它')`）；`country=m3u` 返回 `[]`；其余参数/响应不变。
- 新增 `GET /api/channel-groups`（需登录，路由在 `channels.py` 内定义第二个 `groups_router = APIRouter(prefix="/api/channel-groups", dependencies=[Depends(require_auth)])` 并在 `main.py` include）：返回 `[{"title": str, "channel_count": int}]`，统计 `source='m3u' AND removed_at IS NULL AND disabled=0` 按有效分组名聚合，按 `title` 升序。

- [ ] **Step 1: 写失败测试**

`tests/test_api_countries.py` 追加：
```python
def test_countries_hide_m3u_sentinel_and_reject_enabling_it(tmp_path):
    with make_client(tmp_path) as (client, manager):
        login(client)
        codes = [c["code"] for c in client.get("/api/countries").json()]
        assert "m3u" not in codes
        assert client.put("/api/countries", json={"enabled": ["m3u"]}).status_code == 400
```

`tests/test_api_channels.py` 追加：
```python
def test_channels_m3u_fields_filters_and_groups_endpoint(tmp_path):
    with make_client(tmp_path) as (client, manager):
        login(client)
        dbp = tmp_path / "fwtvgate.db"
        conn = db.connect(dbp)
        insert_country(conn, "cn", name_en="China", name_zh="中国", enabled=1)
        fam = insert_channel(conn, nanoid="f1", country="cn", name_en="CCTV-1", name_zh="央视一套", languages=["zho"])
        insert_stream(conn, "http://f/1.m3u8", channel_id=fam, status="ok", ever_ok=1, latency_ms=10)
        c1 = insert_channel(conn, nanoid="m3u:1", country="m3u", name_en="B台", name_zh="B台", source="m3u", canonical_key="b", group_title="央视频道")
        sid = insert_stream(conn, "http://m/1.m3u8", channel_id=c1, status="ok", ever_ok=1, latency_ms=5)
        conn.execute("INSERT INTO channel_streams(channel_id, stream_id, source) VALUES (?,?,'collect')", (c1, sid))
        conn.commit(); conn.close()
        all_ch = client.get("/api/channels").json()
        by_id = {c["id"]: c for c in all_ch}
        assert by_id[c1]["source"] == "m3u" and by_id[c1]["group_title"] == "央视频道"
        assert by_id[fam]["source"] == "famelack" and by_id[fam]["group_title"] is None
        assert len(by_id[c1]["streams"]) == 1  # 两条来源链接只返回一条流
        assert client.get("/api/channels", params={"source": "m3u"}).json()[0]["id"] == c1
        assert client.get("/api/channels", params={"source": "famelack"}).json()[0]["id"] == fam
        assert client.get("/api/channels", params={"group": "央视频道"}).json()[0]["id"] == c1
        assert client.get("/api/channels", params={"source": "bad"}).status_code == 400
        assert client.get("/api/channels", params={"country": "m3u"}).json() == []
        groups = client.get("/api/channel-groups").json()
        assert groups == [{"title": "央视频道", "channel_count": 1}]
        client.post("/api/auth/logout")
        assert client.get("/api/channel-groups").status_code == 401
```

`tests/test_api_playlist.py` 追加：插入 m3u 频道（group_title 央视频道）的可用流，`GET /playlist.m3u` 含 `group-title="央视频道"`，`GET /playlist/m3u.m3u` 返回 404。

（测试文件里若没有导入 `db`/`insert_channel`/`insert_stream`，按现有文件的导入风格补上。）

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_api_countries.py tests/test_api_channels.py tests/test_api_playlist.py -v`
Expected: 新测试 FAIL（字段缺失/哨兵出现/端点 404）

- [ ] **Step 3: 实现 API 变更**

`countries.py`：`_list_countries` 加 `WHERE code != 'm3u'`；`set_countries` 的 `existing` 排除 `'m3u'`（传入即 unknown → 400）。
`channels.py`：`_CHANNEL_COLUMNS` 加 `source, group_title`，payload 加两字段；`_STREAMS` 查询用 `DISTINCT`/`GROUP BY cs.channel_id, s.id` 去重；`list_channels` 增加 `source`/`group` 参数与 `country=m3u` 早返回 `[]`；新增 `groups_router` 端点（查询有效分组名与计数）。
`main.py`：`app.include_router(channels_api.groups_router)` 放在静态挂载之前。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_api_countries.py tests/test_api_channels.py tests/test_api_streams.py tests/test_api_playlist.py tests/test_api_system.py -v`，然后 `uv run pytest -q`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/api/countries.py app/api/channels.py app/main.py tests/test_api_countries.py tests/test_api_channels.py tests/test_api_playlist.py
git commit -m "feat: 频道 API 支持 M3U 来源/分组与分组统计端点"
```

---

### Task 11: 管理前端适配

**Files:**
- Modify: `admin-web/src/types.ts`、`admin-web/src/views/ChannelsView.vue`、`admin-web/src/views/StatusView.vue`
- Test: 无前端测试框架；验证 `cd admin-web && npm run build`。

**Interfaces:**
- `types.ts`：`Channel` 加 `source: "famelack" | "m3u"`、`group_title: string | null`；新增 `ChannelGroup { title: string; channel_count: number }`；`RunSummary` 加可选 `m3u?: { feeds_ok: number; feeds_failed: string[]; entries: number; filtered_vod: number; filtered_youtube: number; filtered_invalid: number; created: number; merged: number; removed_channels: number; links_added: number }`。
- `ChannelsView.vue`：新增 `groups` ref 与 `filterGroup` ref；`onMounted` 同时加载 `/api/channel-groups`；筛选栏增加“分组”下拉（空=全部；选项来自 groups）；`buildQuery()` 在选中时加 `group` 参数；表格“分组”列显示：`ch.source === "m3u" ? (ch.group_title || "其它") : countryName(ch.country)`（用已加载 countries 的映射，找不到时显示 code）；保留现有译文编辑/启停/展开操作。
- `StatusView.vue`：最近一次运行摘要中，若 `summary.m3u` 存在，显示一行 M3U 摘要（feeds 成功/失败数、entries、过滤 vod/youtube/invalid、新建/合并/移除、新增线路）；旧记录无 `m3u` 时正常显示不报错。

- [ ] **Step 1: 实现上述前端改动**

- [ ] **Step 2: 验证构建**

Run: `cd admin-web && npm run build`
Expected: 退出码 0。

- [ ] **Step 3: Commit**

```bash
git add admin-web/src/types.ts admin-web/src/views/ChannelsView.vue admin-web/src/views/StatusView.vue
git commit -m "feat: 管理页支持 M3U 分组筛选与采集摘要"
```
