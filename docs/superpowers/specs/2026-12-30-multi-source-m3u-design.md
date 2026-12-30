# 多源接入设计：Collect-IPTV + HerbertHe iptv-sources

- 日期：2026-12-30
- 状态：待评审
- 关联：`docs/superpowers/specs/2026-12-25-fwtvgate-design.md`（主设计，本文件描述增量）
- 前置说明：`docs/superpowers/specs/2026-12-29-youtube-sources-design.md`（YouTube 支持）**作废**，不并入本次实现；未合并的 `worktree-fwtvgate-youtube` 分支保留但不再使用。

## 1. 意图与背景

现有 fwTvGate 只从 `famelack/famelack-data` 的 JSON 采集频道（已启用 CN/HK/TW 共 123 条）。用户希望：

- 采集源增加两个现成的 M3U 聚合源：`https://zilong7728.github.io/Collect-IPTV/` 和 `https://github.com/HerbertHe/iptv-sources`。
- 不再要 YouTube 来源（famelack 的 `sources.youtube` 继续忽略；新 M3U 源里若出现 YouTube 链接也丢弃）。
- 整个处理链保持：**采集 → 去重 → 验证有效性 → 生成播放列表链接**。
- 新 M3U 源先不做国家/地区限制，全部采集；现有 famelack 仍按管理页已启用的国家（默认 CN/HK/TW）。
- 跨源同名频道合并为一条（去重到频道级），线路合并后统一探测选最佳流。
- 只收直播电视频道，不收点播（电视剧合集、历年春晚回放等），按内容特征规则过滤而不是写死频道名单。

### 上游数据事实（2026-12-30 实查）

**Collect-IPTV**

- 入口站点 `https://zilong7728.github.io/Collect-IPTV/` 的页面读取仓库 `zilong7728/Collect-IPTV` 的 `README.md`，解析出 `best_sorted.m3u`（每 4 小时由 GitHub Actions 更新）。
- 文件地址：`https://raw.githubusercontent.com/zilong7728/Collect-IPTV/refs/heads/main/best_sorted.m3u`，备用 `https://cdn.jsdelivr.net/gh/zilong7728/Collect-IPTV@main/best_sorted.m3u`（实测可用）。
- 当前 522 条 `#EXTINF`、492 个不同 URL；字段只有 `tvg-name`（中文名）、`tvg-logo`、`group-title`（分类）、显示名；无 `tvg-id`、无国家、无语言。不含 YouTube 链接。
- 分类：`其他频道` 186、`浙江频道` 62、`湖南频道` 52、`卫视频道` 24、`港澳台频道` 17、`江苏频道` 16、`广东频道` 15、`四川频道` 14、`河北频道` 13、`央视频道` 10 等。
- `其他频道` 里可见两类点播：76 条来自 `live.metshop.top/huya/<id>` 或 `/yy/<id>` 的电视剧回放（如《三国演义》《狂飙》）；约 57 条来自 `alimov2.a.kwimgs.com`（`.mp4`）、`txmov2.a.kwimgs.com`、`p2.bdstatic.com` 及 `res.cctvnews.cctv.com/.../record/` 的春晚录像（名称形如 `1993年春晚`、`春晚2024`）。其余 50 余条是正常直播台（Astro AOD、Bloomberg Asia、CBC News、CNA、DW、RTHK31/32、TVB News、澳视澳门 等）。

**HerbertHe/iptv-sources**

- 仓库 `HerbertHe/iptv-sources` 把多个上游列表聚合成 23 个 M3U，托管在 `https://m3u.ibert.me/<name>.m3u`；备用镜像 `https://cdn.jsdelivr.net/gh/HerbertHe/iptv-sources@gh-pages/<name>.m3u`（实测可用）。
- 23 个列表里 2 个是全球列表（`o_all.m3u` 10449 条、`all.m3u` 490 条，本次不采）；其余 21 个中文相关列表（本次全部采集）：
  `cn`、`cn_c`、`cn_n`、`cn_p`、`cymz6_lives`、`fmml_index`、`fmml_ipv6`、`fmml_itv`、`j_home`、`j_iptv`、`o_cn`、`o_s_cn`、`o_s_cn_112114`、`o_s_cn_cctv`、`o_s_cn_cgtn`、`q_bj_iptv_mobile`、`q_bj_iptv_mobile_m`、`q_bj_iptv_unicom`、`q_bj_iptv_unicom_m`、`y_g`、`ycl_iptv`。
- 单表 0~355 条，去重前约 2000 条；`j_home`、`j_iptv` 当前为 0 条，空列表是合法结果。
- 条目字段：`tvg-name`（多为干净台名，如 `CCTV1`）、`tvg-id`、`tvg-country`、`tvg-language`、`tvg-logo`、`group-title`、显示名（如 `[BD]cctv1`、`CCTV-1 综合`）。
- 与 famelack 的现有 123 条相比，原始规范化后仅约 16 条同名命中（`CGTN`、`浙江*`、`Pet Club TV` 等）；需要去掉画质后缀（`1080P`、`HD`、`4K`）、繁简差异后才会有更多合并。

**现有实现的关键约束**

- `channels.country` 是 `NOT NULL REFERENCES countries(code)`；`UNIQUE(country, nanoid)`。
- `streams` 按 URL 全局去重（`url_hash UNIQUE`），`channel_streams(channel_id, stream_id)` 没有来源标记。
- `playlist.build_playlist` 按启用的国家分组，`group-title` 取 `countries.name_zh`。
- `prober.select_stream_ids_for_probe` 只选“所在国家 enabled=1”的频道下的流；`pipeline` 的待翻译名单也只取 enabled 国家。
- `apply_country_channels` 会删除该频道不再出现的旧链接（目前没有 source 维度）。
- `refresh_runs.summary` 是一组固定键，前端 `StatusView` 与测试对它做精确断言。

## 2. 目标

- famelack + Collect-IPTV（1 个 M3U）+ HerbertHe 中文列表（21 个 M3U）三路源接入同一次刷新流水线，每路失败互不影响已有数据。
- 采集 → 去重 → 探测 → 生成播放列表全链路贯通；新源不做地区过滤。
- 跨源同名频道合并为一条频道，线路合并；同一 URL 全局只探测一次；未命中的 M3U 频道按 `group-title` 分组展示。
- M3U 源过滤掉点播内容与 YouTube 链接；famelack 的 `sources.youtube` 忽略。
- 管理页面能看到每个频道的来源/分组，按分组筛选、编辑译文与启停；状态页能看到 M3U 采集摘要。

## 3. 非目标

- 不解析/代理/转码任何流；不引入 yt-dlp 或 YouTube 支持。
- 不采集 HerbertHe 的两个全球列表 `o_all.m3u`、`all.m3u`。
- 不做模糊语义/别名表匹配（除规范化规则外不维护“央视一套=CCTV1”这类映射表）；匹配不到就各自成台。
- 不新增按 M3U 分组访问的播放列表路由（`/playlist/{cc}.m3u` 仍只服务 famelack 国家）。
- 不为 M3U 频道自动调用 LLM 翻译；译文可走词典/人工。
- 不保证 M3U 条目中的 `tvg-logo`、EPG 信息入库。

## 4. 反目标（技术上能跑但算失败）

- 某个 M3U feed 拉取失败或返回坏数据时清空/删减已有频道、线路或播放列表。
- 点播（剧集、春晚回放）或 YouTube 链接进入播放列表。
- 合并逻辑把两个不同频道误并（例如只按“包含”关系匹配、或不同国家同名频道随意并）。
- 新源数据导致 famelack 原有的国家筛选、geo-blocked 过滤、译文优先级、探测阈值行为回归。
- 迁移破坏已有数据卷（`/data/fwtvgate.db`）里的频道、流、译文和设置。

## 5. 约束

- 不新增运行依赖（沿用 httpx / 标准库）。
- 抓取沿用现有重试与备用路径模式：每个基址重试 2 次指数退避后切下一个；M3U 拉取超时 15 秒。
- 时间戳统一走 `app/timeutil.py`（UTC ISO-8601 秒精度）；同步 SQLite（无 ORM）；每个写步骤自己 commit。
- 测试命令 `uv run pytest`（已知 1 条第三方 Starlette/httpx 弃用警告可接受）；每个任务一次提交。
- 播放列表只从本地 SQLite 生成；写文件仍原子替换。
- 既有测试表达的行为尽量保留；因新语义必须改变的测试要明确说明（见 §9）。

## 6. 方案选择

### 6.1 M3U 源的接入方式

- **A. 独立来源接入频道模型（已选）**：`channels` 增加 `source`（`famelack`/`m3u`）、`group_title`、`canonical_key`；`channel_streams` 增加 `source`（feed 标识）并升级主键；M3U 新建频道用哨兵国家码 `m3u` 满足外键，播放列表按“国家分组 + M3U 分组”生成。
- B. 把 Collect 的每个 `group-title` 建成 `countries` 表的伪国家：改动小，但把“分类”和“国家”混在一张表，分类改名即产生新伪国家，且仍需每条链接的来源标记才能正确软删除，淘汰。
- C. 新源单独存表，只在生成播放列表时内存合并：持久化、管理页、探测、禁用都要两套逻辑，淘汰。

### 6.2 跨源去重口径

- **B. 按规范化频道名跨源合并（已选）**：三个源的同名频道合并为一条频道，线路合并、统一探测后选最佳流；未命中已有频道的 M3U 条目按自身 `group-title` 分组新建。
- A. 仅按 URL 去重、同名频道不合并：简单但同一频道会出现多条，淘汰（用户已选 B）。

### 6.3 HerbertHe 采集范围

- **A. 只采集中文相关 21 个列表（已选）**：不含 `o_all.m3u`、`all.m3u` 两个全球列表。
- B. 全部 23 个（含全球 1 万多条）：频道量与非华语内容过大，淘汰。

### 6.4 点播过滤

- **A. 按内容特征统一规则过滤（已选）**：名称/URL 特征识别点播；所有 M3U feed 共用同一规则函数。
- B. 只采集白名单分类（排除 `其他频道`）：会丢掉 Astro AOD、DW、CBC 等正常直播台，淘汰。
- C. 写死剧名名单：不可维护，淘汰。

### 6.5 YouTube

- 放弃未合并的 `worktree-fwtvgate-youtube` 分支与 `2026-12-29-youtube-sources-design.md`；famelack 的 `sources.youtube` 继续忽略；M3U 解析时丢弃 YouTube 主机 URL。

## 7. 设计

### 7.1 源定义与抓取（`app/m3u.py`）

```python
@dataclass(frozen=True)
class M3UFeed:
    feed_id: str        # 链接来源标识，也是 channel_streams.source 的值
    bases: tuple[str, ...]
    path: str

COLLECT_FEEDS = (
    M3UFeed("collect", (
        "https://raw.githubusercontent.com/zilong7728/Collect-IPTV/refs/heads/main/",
        "https://cdn.jsdelivr.net/gh/zilong7728/Collect-IPTV@main/",
    ), "best_sorted.m3u"),
)
```

- Collect：`feed_id="collect"`，bases = `("https://raw.githubusercontent.com/zilong7728/Collect-IPTV/refs/heads/main/", "https://cdn.jsdelivr.net/gh/zilong7728/Collect-IPTV@main/")`，path = `best_sorted.m3u`。
- HerbertHe：bases = `("https://m3u.ibert.me/", "https://cdn.jsdelivr.net/gh/HerbertHe/iptv-sources@gh-pages/")`；对 §1 列出的 21 个列表各生成一个 feed，`feed_id = f"herbert:{name}"`，`path = f"{name}.m3u"`。
- `DEFAULT_M3U_FEEDS = COLLECT_FEEDS + HERBERT_FEEDS`（顺序固定：先 Collect，再 Herbert 列表按名字顺序）。
- `app/fetcher.py` 增加 `async def fetch_text_from(self, bases: Sequence[str], path: str) -> str` 与 `async def fetch_text(self, path: str) -> str`（后者等价于 `fetch_text_from(self._bases, path)`）：与 `fetch_json` 相同的基址遍历、`retries+1` 次、指数退避、成功判定 200 且可解码为 UTF-8 文本；`fetch_json` 可复用同一核心再 `json.loads`。M3U 拉取复用一个 `Fetcher` 传各 feed 自己的 `bases`，不新增依赖、不创建新客户端。
- `run_refresh_pipeline` 增加关键字参数 `m3u_feeds: Sequence[M3UFeed] = DEFAULT_M3U_FEEDS`，便于测试注入本地 Mock 基址或空序列 `()`（空序列表示不配置 M3U 源）；`main.py` 的调用不传该参数，使用默认真实源。
- 单个 feed 失败（所有基址重试仍失败、或文本缺少 `#EXTM3U` 头）只记录该 feed 错误并跳过该 feed，不影响其他 feed。
- 抓取并发：同一轮内用 `asyncio.Semaphore(8)` 限制并发同时抓取所有 feed（避免某个坏主机按 22 个 feed 串行阻塞刷新）；结果按 `m3u_feeds` 原顺序收集并保存为 `(feed, text|error)` 列表，后续解析/过滤/入库仍按原顺序串行执行（保证合并在首个创建频道的 feed 上确定）。

### 7.2 M3U 解析、过滤与名称归一化（`app/m3u.py` + `app/matching.py`）

**解析** `parse_m3u(text: str) -> list[M3UEntry]`

- 文本必须以 `#EXTM3U` 开头（允许 BOM/前后空白）；否则抛 `M3UParseError`，调用方按 feed 失败处理（保留旧数据）。
- 逐行扫描：`#EXTINF:` 行解析属性 `tvg-name`、`group-title`、`tvg-language`（引号可有可无：`attr="value"` 或 `attr='value'`）；显示名取最后一个逗号之后的文本（去首尾空白）。下一条非空、非 `#` 开头的行作为 URL（仅接受 `http://`/`https://`，否则跳过该条）；`#EXTGRP:` 若出现可作为 group-title 兜底。缺少 URL 或名称为空的条目不产出。
- `M3UEntry` 字段：`name`（`tvg-name.strip()` 非空则用它，否则用显示名）、`display_name`（原显示名）、`group_title`（去空白，可为空）、`language`（可为空）、`url`（去空白）。

**过滤**

- `is_youtube_url(url)`：host 属于 `youtube.com`、`www.youtube.com`、`m.youtube.com`、`youtu.be`、`youtube-nocookie.com`、`www.youtube-nocookie.com`（大小写不敏感；畸形 URL 返回 False 不抛异常）。命中则丢弃，计入 `filtered_youtube`。
- `is_vod_entry(entry)` 命中任一即丢弃，计入 `filtered_vod`：

  1. 名称（`entry.name` 或 `display_name`）包含 `春晚`，或匹配 `^\s*(19|20)\d{2}\s*年`，或包含 `合集`、`回放`、`完整版`、`全集`；
  2. URL 路径（忽略 query，大小写不敏感）以 `.mp4`、`.mkv`、`.avi`、`.mov` 结尾，或包含 `/record/`；
  3. `group_title == "其他频道"` 且 URL 路径匹配 `/(huya|yy)/\d+`（第三方直播间的剧集回放）。
- 规则误伤风险由测试覆盖（直播台如 `环球电视`、`CCTV5+`、`凤凰资讯`（.flv 直播）不得被过滤）。
- 归一化后主键与显示名键都为空的条目（纯符号/emoji/标点）在过滤阶段丢弃，计入 `filtered_invalid`（不进入入库，避免 `canonical_key` 为空导致的重复建台）。

**名称归一化** `app/matching.py`

- `normalize_channel_name(name: str) -> str | None`：
  1. `unicodedata.normalize("NFKC", name)`；
  2. 常见繁体字转简体（模块内静态映射表，至少覆盖 Collect 生成器的字表及 `鳳/鳳凰/資訊/無/綫/電視/臺/新聞/綜合/財經/體育/衛視/國際` 等频道名常见字）；
  3. `casefold()`；
  4. 去掉首尾的 `[BD]`/`[HD]`/`[SD]`/`[4K]`/`（1080P）` 等方/圆括号画质标签（不区分大小写），并反复去掉首尾独立的画质词：`HD`、`SD`、`UHD`、`4K`、`8K`、`1080P`、`720P`、`540P`、`高清`、`超清`、`标清`、`蓝光`、`藍光`、`原画`、`流畅`（`翡翠台4K` → `翡翠台`，`TVB翡翠台 1080P` → `tvb翡翠台`）；
  5. 去掉空白与标点 `[\s\-_/\\|·•.,，。、:：;；!！?？'"“”‘’()（）\[\]【】《》<>「」『』]+`；保留 `+`、`&` 与字母数字 CJK；
  6. 结果为空返回 `None`。
- `channel_match_keys_for_entry(entry) -> list[str]`：`[normalize(name), normalize(display_name)]` 去空去重，保持顺序（`name` 为主键候选）。
- `channel_match_keys_for_channel(row) -> set[str]`：对 `name_en`、`name_zh`、`name_zh_manual` 分别归一化，去空。

### 7.3 数据模型与迁移

新装库（`app/db.py` 的 `SCHEMA`）：

- `channels` 新增列：`source TEXT NOT NULL DEFAULT 'famelack'`、`group_title TEXT`、`canonical_key TEXT`；新增部分唯一索引 `CREATE UNIQUE INDEX uq_channels_canonical_key ON channels(canonical_key) WHERE canonical_key IS NOT NULL`，以及 `idx_channels_source(source)`。
- `channel_streams` 结构变为：`channel_id INTEGER NOT NULL REFERENCES channels(id) ON DELETE CASCADE`、`stream_id INTEGER NOT NULL REFERENCES streams(id) ON DELETE CASCADE`、`source TEXT NOT NULL DEFAULT 'famelack'`、`PRIMARY KEY (channel_id, stream_id, source)`。
- `countries` 增加一条哨兵行：`code='m3u'`、`name_en='M3U'`、`name_zh='M3U'`、`enabled=0`（`INSERT OR IGNORE`）。所有国家列表/启用 API 都排除 `code='m3u'`。

已存在数据库的迁移（`init_db` 内，幂等）：

1. `PRAGMA table_info(channels)` 缺少 `source`/`group_title`/`canonical_key` 时逐列 `ALTER TABLE channels ADD COLUMN ...`（默认值按上面），并创建两个索引。
2. `PRAGMA table_info(channel_streams)` 缺少 `source` 时：`CREATE TABLE channel_streams_new (...新结构...)` → `INSERT INTO channel_streams_new(channel_id, stream_id, source) SELECT channel_id, stream_id, 'famelack' FROM channel_streams` → `DROP TABLE channel_streams` → `ALTER TABLE channel_streams_new RENAME TO channel_streams`（`PRAGMA foreign_keys=OFF` 包裹，提交后再打开）。
3. 插入 `countries` 哨兵行 `m3u`。
4. 迁移必须用“旧版 schema 建库 → 写入样本数据 → 再 `init_db`”的测试验证数据不丢、默认 `source='famelack'`、幂等。

M3U 新建频道的字段约定：

- `country='m3u'`、`source='m3u'`、`group_title = entry.group_title or '其它'`、`canonical_key = 主匹配键（entry.name 的 normalize 结果，空则 display_name 的）`、`nanoid = 'm3u:' + sha1(canonical_key.encode()).hexdigest()[:16]`。
- `name_en = name_zh = entry.name`、`translation_source='none'`、`languages='[]'`、`is_geo_blocked=0`、`disabled=0`、`first_seen_at=last_seen_at=now`、`removed_at=NULL`。
- 已存在 M3U 频道（按 `canonical_key` 找到，包含 `removed_at` 非空的）：`removed_at=NULL`、`last_seen_at=now`、空 `group_title` 时补上；仅当 `translation_source='none'` 且 `name_zh_manual IS NULL` 时把 `name_en`/`name_zh` 更新为最新 `entry.name`。

famelack 频道字段不变，新增写入 `source='famelack'`（表默认值即可）。

### 7.4 入库与去重流程

**famelack 侧改动（`apply_country_channels`）**

- 新链接插入 `channel_streams(channel_id, stream_id, source)` 用 `source='famelack'`。
- 删除该频道不再出现的旧链接时，只删 `source='famelack'` 且 stream 不在本次 URL 集合中的行（不能误删合并进来的 M3U 线路）。
- 其余软删除、`channel_count`、`url_hash` 去重逻辑不变。

**M3U 入库** `apply_m3u_feeds(conn, feed_entries: Sequence[tuple[str, Sequence[M3UEntry]]], *, now: str) -> M3UIngestResult`

- 只接收已成功解析的 feed（失败的 feed 不在列表里，其旧链接与频道不动）。
- 目标频道索引在开始时构建一次并随新建动态更新：
  - 候选频道：`source='famelack'` 且 `removed_at IS NULL` 且所在国家 `enabled=1` 的频道，加上 `source='m3u'` 且 `removed_at IS NULL` 的频道。
  - `key -> [channel_id,...]` 映射来自 `channel_match_keys_for_channel`。
- 按 `m3u_feeds` 顺序遍历各 feed 的条目（feed 内按文件出现顺序）：
  1. 用 `channel_match_keys_for_entry(entry)` 依次查索引，**匹配优先级**：
     - 先查同类 key 下 `source='famelack'` 的候选频道（取 id 最小者）；
     - 没有 famelack 候选时再取 `source='m3u'` 的候选频道（取 id 最小者）；
     - 主键（`entry.name`）未命中再试 `display_name` 的键；
     - 都未命中则按 `canonical_key` 查已有 M3U 频道（含 `removed_at` 非空的，取 id 最小者）复活并清空 `removed_at`；仍没有则新建 M3U 频道并把其匹配键加入索引。
     这样 famelack 频道永远优先于同名 M3U 频道，后新增的 famelack 频道不会被旧 M3U 频道压住。
  2. 若本次命中的是 famelack 频道，但同一匹配键下还存在其他未软删除的 M3U 频道（早期只由 M3U 创建的同名台），把这些 M3U 频道的现有线路迁移到该 famelack 频道（按原 source 复制 `channel_streams` 行，`INSERT OR IGNORE`），并把这些 M3U 频道写 `removed_at=now`（计入 `removed_channels`）。若 famelack 频道之后又被软删除，下次 M3U 刷新会按 `canonical_key` 复活原 M3U 频道。
  3. 流的全局去重沿用现有规则：`url_hash = sha256(url)`，`streams` 不存在则插入（状态 `unknown`），存在则复用；`INSERT OR IGNORE INTO channel_streams(channel_id, stream_id, source)` 以 `source=feed_id` 建立链接。
  4. 因同一 URL 命中多个 feed/频道时，`channel_streams` 允许同一 `(channel_id, stream_id)` 在不同 source 下各有一行；探测仍只针对 `streams` 唯一行一次。**读取侧去重**：播放列表的流查询（含 `output_all_streams` 模式）和 `/api/channels` 的 `streams` 字段一律按 `streams.id` 去重（`SELECT DISTINCT s.*` / 按 `s.id` 分组），保证同一频道同一 URL 不会出现两次、`output_all_streams` 不重复输出 URL。
- 每个成功 feed 处理完后：删除 `channel_streams WHERE source=feed_id` 中不在本次 `(channel_id, stream_id)` 集合内的行。
- 全部 feed 处理完后：对 `source='m3u' AND removed_at IS NULL` 且已无任何 `channel_streams` 行的频道写 `removed_at=now`。
- `M3UIngestResult`：`feeds_ok`、`feeds_failed: list[str]`、`entries`、`filtered_vod`、`filtered_youtube`、`filtered_invalid`、`created`、`merged`、`removed_channels`、`links_added`（统计口径写进摘要）。
- 跨源合并限制说明：只与“启用国家的 famelack 频道 + M3U 频道”匹配；某国家之后被禁用时，已合并到其频道的线路随该频道一起从播放列表消失（不拆回 M3U 频道），重新启用后恢复。

### 7.5 刷新流水线（`run_refresh_pipeline`）

新步骤顺序：

1. 建 run 行（`running`）。
2. **famelack 元数据**：拉取并校验 `countries_metadata.json`、`languages_metadata.json`。失败则记 `errors`、置 `famelack_failed=True`，跳过 famelack 的国家 upsert 与国家拉取（已有国家/频道/链接不动），继续执行 M3U。
3. **famelack 国家**：同现状（enabled 国家逐个 `fetch_country → validate → apply_country_channels`；单国失败记错误、保留旧数据）。`apply_country_channels` 的 `source='famelack'` 链接语义见 §7.4。
4. **M3U feeds**：按 `m3u_feeds` 参数顺序（默认 `DEFAULT_M3U_FEEDS`）；每个 feed 用 `fetcher.fetch_text_from(feed.bases, feed.path)` 拉文本 → 校验头 → 解析 → 过滤点播/YouTube → 成功者加入 `feed_entries`；失败（FetchError / M3UParseError）记 `errors` 与 `feeds_failed`，不动该 feed 旧数据。全部成功后调一次 `apply_m3u_feeds`。`m3u_feeds=()` 时直接跳过本步且不产生失败记录。
5. **翻译**：待翻译名单查询增加条件 `ch.source='famelack'`（M3U 频道不送 LLM）；`translate_missing` + `refresh_channel_names` 不变。词典/人工译文仍对 M3U 频道生效（`refresh_channel_names` 覆盖全部频道）。
6. **探测**：`select_stream_ids_for_probe` 的频道条件改为：`ch.removed_at IS NULL AND (ch.source='m3u' OR co.enabled=1)`（`ch.source='m3u'` 的频道不看哨兵国家是否 enabled）。其余 TTL、禁用、去重不变。
7. **播放列表**：`regenerate_playlist` 按 §7.6 生成。
8. 结束 run，写 `status`、`summary`、`error`。

终态判定：

- 外层未捕获异常 → `failed`（行为同现状）。
- famelack 元数据失败 **且** 没有任何 M3U feed 成功（包括 `m3u_feeds=()` 未配置任何 feed 的情况）→ `failed`；跳过步骤 5~7，不重写播放列表文件（与现有“元数据失败保持旧文件”测试一致）。
- 任一 famelack 国家失败 / famelack 元数据失败但部分 M3U 成功 / 部分 M3U feed 失败（其他来源成功）→ `partial`。
- 否则 `success`。

`refresh_runs.summary` 在现有键基础上新增：

```json
"m3u": {
  "feeds_ok": 0, "feeds_failed": [], "entries": 0,
  "filtered_vod": 0, "filtered_youtube": 0, "filtered_invalid": 0,
  "created": 0, "merged": 0, "removed_channels": 0, "links_added": 0
}
```

兼容性：升级前写入的旧 `refresh_runs.summary` 没有 `m3u` 键，前端和 API 消费者必须按可选处理（summary 原样透出，不做补齐）。

famelack 元数据失败时 `countries_fetched=0`、`countries_failed=[]`、`ingest` 全 0，`errors` 含原因。`has_successful_run` 语义不变。

### 7.6 播放列表生成（`app/playlist.py`）

- 分组集合 = famelack 已启用国家（按 `code` 升序）+ M3U 分组（`source='m3u' AND removed_at IS NULL` 的频道按 `group_title` 去重，空分组归 `其它`，按分组名字典序排在所有国家分组之后）。
- 国家分组：查询条件增加 `source='famelack'`；`group-title` 仍为国家中文名；geo-blocked 过滤、`name_en COLLATE NOCASE, id` 排序、可用流条件与最佳流选择全部不变（合并到该频道的 M3U 线路参与同一排序）。
- M3U 分组：查询 `source='m3u' AND removed_at IS NULL AND disabled=0`；频道按 `name_en COLLATE NOCASE, id` 排序；`group-title` 用该频道 `group_title`；`tvg-id` 用频道 `nanoid`；`tvg-name`/显示名用频道 `name_zh`；`tvg-language` 因 `languages=[]` 省略；可用流条件与排序不变。
- `build_playlist(country_code=...)`：仍只支持 famelack 国家码（含未启用/不存在的返回 `None`）；`country_code='m3u'` 返回 `None`（不新增路由）。
- `exclude_geo_blocked`、`output_all_streams` 对两种分组一致生效；空结果仍为 `#EXTM3U\n`。

### 7.7 管理 API 与前端

- `GET /api/countries`：排除 `code='m3u'`；`PUT /api/countries` 的 enabled 列表若包含 `m3u` 或其他不存在码 → 400。
- Channel JSON 新增字段：`source`（`"famelack"`/`"m3u"`）、`group_title`（非空字符串或 null）。其余字段不变。
- `GET /api/channels` 新增查询参数：
  - `source`：`famelack` | `m3u`（可选，非法值 400）；
  - `group`：精确匹配 `group_title`（可选，仅对 `source='m3u'` 频道生效）；
  - 现有 `country`、`status`、`q`、`geo_blocked` 保持不变；`country=m3u` 不是合法国家筛选（走 `source=m3u`），传入时返回空数组而非 400。
  - 每条频道的 `streams` 按 `streams.id` 去重（同 URL 多来源链接只返回一条）。
- 新增 `GET /api/channel-groups`（需登录）：返回 `[{"title": "央视频道", "channel_count": 120}, ...]`，统计 `source='m3u' AND removed_at IS NULL AND disabled=0` 的频道按分组聚合，按 `title` 升序；供前端分组下拉框使用。
- `PATCH /api/channels/{id}`、`PATCH /api/streams/{id}`、`POST /api/streams/{id}/probe` 对 M3U 频道及其流与现有行为一致（含重新生成播放列表）。
- `GET /api/status` / `GET /api/runs` 的 run.summary 原样透出新增 `m3u` 键。
- 前端：
  - `types.ts`：`Channel` 加 `source: "famelack" | "m3u"`、`group_title: string | null`；`RunSummary` 加可选的 `m3u` 块（旧运行记录没有该键）。
  - `ChannelsView.vue`：筛选栏新增“分组”下拉（选项来自 `/api/channel-groups`，空值=全部）；表格“国家”列改为“分组”：famelack 频道显示国家中文名（现有 countries 映射），M3U 频道显示 `group_title` 并可附来源标记；其余操作不变。
  - `StatusView.vue`：最近一次运行摘要显示 M3U 的 feeds 成功/失败数、entries、过滤数、新建/合并/移除数。

### 7.8 探测与翻译

- 探测逻辑（m3u8 2xx + `#EXTM3U`、失败阈值、TTL、手动探测）不变；唯一变化是 §7.5 的选流条件把 M3U 频道纳入。M3U 频道的流与其他流一样受全局 URL 去重（同一 URL 只探测一次）。
- 翻译：M3U 频道 `name_en = name_zh = 原始台名`，`translation_source='none'`，不进 LLM 待翻译名单；词典命中（如 `CGTN` 等）和人工译文（单频道或全局同名）照常生效，`refresh_channel_names` 统一重算。

### 7.9 代码结构与职责

- 新增 `app/matching.py`：名称归一化。
- 新增 `app/m3u.py`：`M3UFeed`/`DEFAULT_M3U_FEEDS`、`parse_m3u`、YouTube/VOD 过滤、`apply_m3u_feeds`、`M3UIngestResult`、YouTube 主机判断。
- 修改 `app/fetcher.py`：增加 `fetch_text`。
- 修改 `app/db.py`：schema 扩展与迁移。
- 修改 `app/pipeline.py`：`apply_country_channels` 的 source 语义、M3U 步骤、摘要与终态、翻译/探测名单调整。
- 修改 `app/prober.py`：选流条件的频道筛选。
- 修改 `app/playlist.py`：多分组生成。
- 修改 `app/api/countries.py`、`app/api/channels.py`、`app/api/system.py`（或新增 groups 路由）：哨兵隐藏、新字段/参数、`/api/channel-groups`。
- 修改 `admin-web/src/types.ts`、`ChannelsView.vue`、`StatusView.vue`。

## 8. 待实现者决定

- 繁简映射表的具体条目与画质词列表微调（以现有测试数据与真实样本为准）。
- `parse_m3u` 的正则/状态机写法与 `#EXTGRP:` 细节。
- `apply_m3u_feeds` 内部 SQL 写法与批处理方式（性能：约 2500 条 M3U 条目 + 100 余 famelack 频道，需在一次刷新内完成）。
- 前端分组下拉的排版细节与来源标记样式。
- 迁移中旧库索引名与临时表命名。

## 9. 验证方式

- `tests/test_matching.py`：归一化（繁简、画质后缀、标点、`CCTV-1` vs `CCTV1`、`TVB翡翠台 1080P` vs `翡翠台` 不误并等）。
- `tests/test_m3u.py`：解析（属性引号、显示名、EXTGRP、缺 URL、无 `#EXTM3U` 头报错）；VOD/YouTube 过滤样例（春晚、年份、`.mp4`、`/record/`、`/huya/`/`/yy/` + `其他频道`、不误伤直播台）；feed 定义含 21 个 Herbert 中文列表且不含 `o_all`/`all`；`fetch_text` 重试/回退。
- `tests/test_m3u_ingest.py`：跨源合并（按 `name_en`/`name_zh`/译文匹配、famelack 优先于 M3U、同类多候选取最小 id、无法匹配则新建、同 feed 与跨 feed 重复名合并、famelack 后到同名时迁移并软删除旧 M3U 频道）；链接 `source` 隔离与按 feed 清理；全局 URL 去重与读取侧去重（同一 URL 多来源链接在播放列表/`output_all_streams`/频道 API 中只出现一次）；软删除与再次出现；`removed_at` 清空；`canonical_key` 唯一；YouTube/VOD/归一化为空（`filtered_invalid`）条目根本不入 streams。
- `tests/test_db.py`：旧 schema 迁移保留数据、默认 `source='famelack'`、迁移幂等、哨兵 `m3u` 存在。
- `tests/test_ingest.py`：famelack 链接 `source='famelack'`，旧链接清理不删除合并的 M3U 链接。
- `tests/test_pipeline.py`：端到端（famelack + Collect + Herbert 模拟：合并台选最佳流、M3U-only 台进播放列表且分组正确、VOD 被过滤、某 feed 500 保留旧线路、元数据失败但 M3U 成功 → `partial` 且播放列表更新、全部来源失败 → `failed` 且旧播放列表不动）；现有测试按新摘要键调整，`PipelineHarness` 默认传 `m3u_feeds=()`，M3U 测试传入指向 Mock 基址的 `M3UFeed` 列表。
- `tests/test_playlist.py`：国家分组 + M3U 分组顺序与格式、合并频道归国家分组、geo/output_all_streams 行为、`country_code='m3u'` 返回 None。
- `tests/test_api_channels.py` / `test_api_countries.py` / `test_api_playlist.py` / `test_api_system.py`：新字段与筛选、`/api/channel-groups`、哨兵国家隐藏、M3U 频道 PATCH 与播放列表联动、summary 透出。
- 前端：`cd admin-web && npm run build` 退出 0。
- 容器冒烟：`docker compose up -d --build` 后首轮刷新摘要中各源 feeds 成功、播放列表包含合并后的频道与 M3U 分组，且无点播/YouTube 条目。

## 10. 说明与假设

- “不要限制国家和地区”按用户确认理解为：新 M3U 源不做地区过滤；famelack 仍按现有“已启用国家”（默认 CN/HK/TW）工作，不自动启用全部 175 个国家。
- 用户已确认放弃 YouTube 支持（未合并分支保留在本地，不参与本次构建；是否删除由用户决定）。
