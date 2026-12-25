# fwTvGate 设计文档

- 日期：2026-12-25
- 状态：待评审
- 项目目录：`/Users/lujun/projects/fwTvGate`（独立仓库）

## 1. 意图与背景

fwTvGate 是一个部署在内网 Docker 上的 IPTV 播放源（M3U 播放列表）服务。

- 数据来源：GitHub 仓库 `famelack/famelack-data` 中的 `tv/` 数据。
- 宿主机能访问 GitHub 和外网流媒体；观看端（播放器）也能直接连接外网 m3u8 源，因此 **fwTvGate 不代理、不转码视频流**，只生成指向原始流地址的播放列表。
- 工作流程：按宿主机上配置的国家/地区定期从 GitHub 拉取频道数据 → 把英文频道名翻译成中文 → 探测每个流地址是否可用 → 保存到宿主机 → 生成 M3U 播放列表并通过 HTTP 提供。
- 提供管理页面：配置国家/地区、查看频道与探测状态、手动刷新、调整参数。

### 上游数据事实（2026-12-25 实查）

- `tv/countries/{cc}.json`：小写两位国家码，共 175 个文件。每个文件是频道数组，条目结构：
  ```json
  {
    "nanoid": "aMJAlbdlzTVVGv",
    "name": "ABN China",
    "sources": { "streams": ["https://...m3u8"] },
    "languages": ["zho"],
    "country": "cn",
    "isGeoBlocked": false
  }
  ```
- `tv/countries_metadata.json`：大写国家码 → `{ country, capital, timeZone, hasChannels, channelCount }`，`country` 为英文国名。
- `tv/languages_metadata.json`：ISO 639-3 语言码 → 英文名与条目数。
- 频道量级：全库 7338 个；CN 77、HK 5、TW 37、US 1558、JP 34、CA 155、AU 54。
- 协议 MIT；README 明确：字段名、文件路径和结构可能无通知变化；生产使用建议自行缓存/镜像，不要直接回源。
- 同一频道 `sources.streams` 可能有多个线路；不同频道之间也可能出现重复 URL。

## 2. 目标

- 单容器部署在内网 Docker，有持久化数据卷，容器重启不丢失配置、缓存和播放列表。
- 按可配置的国家/地区定期拉取 `tv/countries/{cc}.json`，增量更新本地数据。
- 英文频道名翻译为中文：内置词典优先，未命中的新名字在配置了 LLM 时走 LLM，结果永久缓存；人工可在页面上改译文。
- 探测每条流地址，只把可用流放进播放列表；不可用的流有连续失败阈值保护，不会因一次网络抖动被删掉。
- 对外提供无需鉴权的 M3U 播放列表：`/playlist.m3u`（全部已启用地区）和 `/playlist/{cc}.m3u`（单地区）。
- 管理页面可以配置地区、查看/禁用频道和线路、手动刷新和单条探测、调整探测与刷新参数。

## 3. 非目标

- 不做视频流代理、转发、转码、混流。
- 不做 EPG（节目单）。
- 不处理 `radio/`、`webcams/` 数据（数据层设计不排除以后扩展）。
- 不做多用户/角色权限；只有一个管理员。
- 不内置 HTTPS，由外层反向代理负责（如有需要）。
- 不做 DIYP TXT 等其他播放列表格式（后续可加）。

## 4. 反目标（技术上能跑但算失败）

- 探测误杀：因一次超时/网络抖动把大量可用频道从播放列表里拿掉。
- 拉取失败清空已有数据：上游不可达或返回异常结构时覆盖掉本地最后可用数据。
- 播放列表生成依赖上游在线：播放列表必须始终从本地保存的数据生成，上游挂了也能继续提供旧列表。
- 翻译阻塞刷新：LLM 慢或失败不能拖垮整轮刷新，最坏情况保留英文名。

## 5. 约束

- 新项目，独立目录 `/Users/lujun/projects/fwTvGate`。
- 部署环境：内网 Docker；宿主机可访问 GitHub 和外网流；播放器可直连外网 m3u8。
- 上游 schema 可能变化，解析必须做结构校验，坏数据不能入库。
- 上游并非稳定 CDN：`raw.githubusercontent.com` 可能偶发超时，需要重试与备用获取路径。
- 全库 7338 个频道；只探测已启用地区的流，避免无谓开销（如只开 CN/HK/TW 时约 119 个频道）。

## 6. 方案选择

### 6.1 架构

- **A. 单容器服务（已选）**：Python 3.12 + FastAPI + Uvicorn + SQLite + APScheduler + httpx；管理前端 Vue 3 + Vite + TypeScript，构建产物由 FastAPI 静态托管。一个镜像、一个容器、一个端口（默认 8080），数据都在 `/data` 卷里。
- B. 定时脚本 + nginx 静态文件：镜像最小，但没有管理页面、看不到探测状态，淘汰。
- C. 带流代理的网关：客户端能直连外网 m3u8，不需要代理，增加带宽与复杂度，淘汰。

### 6.2 翻译

- **词典 + 缓存 + 可选 LLM 兜底（已选）**：内置静态词典覆盖常见台名；查词典未命中→若配置了 LLM 则批量调用并把结果永久缓存；未配置或调用失败→保留英文名。LRU 概不重复翻译同一名字；人工译文优先级最高。
- 纯本地翻译模型（Argos 等）：镜像/模型体积 1GB+，短专名质量一般，淘汰。
- 纯 LLM：没配 key 或额度耗尽时全部失效，且成本不必要，淘汰。
- 不翻译：不满足需求。

### 6.3 输出格式

M3U 播放列表（`#EXTM3U` / `#EXTINF`），文件内地址为上游原始 m3u8 URL。用户说的“生成 m3u8 源”按此理解。

## 7. 设计

### 7.1 仓库结构（建议）

```
fwTvGate/
  app/                    # Python 后端
    main.py               # FastAPI 入口、静态托管
    db.py                 # SQLite 连接与迁移
    models.py             # 数据结构
    fetcher.py            # 上游拉取
    translator.py         # 词典 / LLM / 缓存
    prober.py             # 流探测
    pipeline.py           # 刷新流水线
    playlist.py           # M3U 生成
    scheduler.py          # APScheduler 封装
    api/                  # REST 路由
    data/channel_dict.json # 内置词典
  admin-web/              # Vue 3 + Vite + TS 管理页面
  tests/
  docs/
  Dockerfile
  docker-compose.yml
```

### 7.2 运行与部署

- 多阶段构建：Node 构建 `admin-web/` → Python 3.12-slim 运行。
- 环境变量：
  - `FWTGATE_ADMIN_PASSWORD`（必填）：管理员登录密码。
  - `FWTGATE_PORT`（默认 `8080`）。
  - `FWTGATE_DATA_DIR`（默认 `/data`）：放 `fwtvgate.db` 和生成的播放列表。
  - `FWTGATE_SECRET`（可选）：会话签名密钥；未设置时首次启动生成并存到数据目录。
  - `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`（可选）：OpenAI 兼容的 `/chat/completions` 接口；三项齐全才启用 LLM 兜底。
- compose 挂载 `./data:/data`，端口映射 `8080:8080`，`restart: unless-stopped`。
- 首次启动默认启用 CN、HK、TW，并自动跑一轮刷新；之后可在页面改。

### 7.3 数据模型（SQLite）

- `countries(code PK, name_en, name_zh, channel_count, enabled, last_fetched_at, fetch_status)`
- `channels(id PK, nanoid, country, name_en, name_zh, name_zh_manual, translation_source, languages JSON, is_geo_blocked, disabled, first_seen_at, last_seen_at, removed_at)`
  - `name_zh` 为最终展示名，优先级：**频道级人工译文 `name_zh_manual` > 全局人工译文（`translations.source=manual`） > 词典 > LLM 缓存 > 英文原名**。全局人工译文按规范化英文名 `name_key` 匹配。
  - `removed_at` 非空表示上游已不再包含该频道（软删除，不参与生成）。
- `streams(id PK, channel_id FK, url, url_hash UNIQUE, disabled, status, consecutive_failures, ever_ok, last_checked_at, last_ok_at, latency_ms, last_error)`
  - `status`：`unknown` / `ok` / `failed`。
- `translations(name_key PK, name_en, name_zh, source, updated_at)`
  - `name_key` = 英文名规范化（trim + 小写 + 压缩空白）；`source`：`dict` / `llm` / `manual`。
- `settings(key PK, value)`：见 7.7。
- `refresh_runs(id, trigger, started_at, finished_at, status, summary JSON, error)`
- 国家中文名：启动时用内置的 ISO 双字母码→中文国名静态表填充/更新 `countries.name_zh`，不依赖 LLM。

### 7.4 刷新流水线

同一时间只允许一个刷新任务运行（进程内锁）。`POST /api/refresh` 手动触发时若正在运行返回 409；由配置保存（地区、设置）触发的刷新不返回 409，而是置一个“待刷新”标记：当前轮结束后自动再跑一轮，运行期间多次保存合并为一次。

1. **拉取元数据**：`tv/countries_metadata.json`、`tv/languages_metadata.json`。失败则本轮中止，已有数据不动。
2. **拉取已启用国家**：逐个请求 `tv/countries/{cc}.json`（小写码）。获取方式：`raw.githubusercontent.com` 为主，失败重试 2 次（指数退避）后改用备用路径（GitHub API contents 或 jsDelivr 镜像，地址集中配置）。单国失败只影响该国：记录错误，保留该国旧数据，其他国继续。
3. **校验与入库**（只对拉取成功的国家）：
   - 校验为 JSON 数组，条目需有 string `name`、`sources.streams` 为 string 数组；不合格条目跳过并记日志；整个文件结构不对（非数组、全部条目不合格）按拉取失败处理，不清空旧数据。
   - 频道按 `(country, nanoid)` upsert；`sources.streams` 展开为 `streams`，按 `url_hash` 去重（跨频道同 URL 共用一行或各自一行均可，实现者选一种并保持探测状态一致；推荐按 URL 全局去重）。
   - 本次成功拉取中未出现的旧频道写 `removed_at`；再次出现则清空 `removed_at`。
4. **翻译**：对本轮新增或译文缺失的 `name_en`（有规范化 key 的）走 7.5。
5. **探测**：选出待探测流 = 未被禁用的流，且满足其一：从未探测过（`last_checked_at IS NULL`）或 `last_checked_at` 早于 `now - probe_ttl`。并发探测（7.6），写入结果。
6. **生成播放列表**：即使用户有的国家拉取失败，也用本地现有数据重新生成，保证文件时间戳更新且内容一致。
7. **记录** `refresh_runs`（拉取/新增/翻译/探测/可用数量与错误摘要）。

播放列表每次生成都原子替换（写临时文件再 rename），防止读端拿到半截文件。

### 7.5 翻译

- 优先级：频道级人工译文 `name_zh_manual` > 全局人工译文（`translations.source=manual`） > 词典 > LLM 缓存 > 英文原名。
- 人工编辑有两种范围（页面上的“应用到同名频道”勾选框，默认不勾）：
  - 只改当前频道：写 `channels.name_zh_manual`，只影响这一个频道。
  - 应用到同名频道：写 `translations(name_key, source=manual)`，所有规范化英文名相同的频道生效；同时清空被编辑频道的 `name_zh_manual`，让它跟随全局译文。
  - 清空译文即恢复自动翻译（删除对应的 manual 记录/字段）。
- 查 `translations` 表：命中直接用，不再调 LLM。
- 词典：内置 `channel_dict.json`（英文名或规范化英文名 → 中文名），覆盖常见台名（CCTV 各套、卫视、BBC、CNN 等）。词典补充词条进 `translations`（source=`dict`）。
- LLM 兜底（仅当三个 LLM 环境变量齐全）：把未命中的名字按批（默认每批 50 个，可常数）发给 OpenAI 兼容接口，要求返回 JSON 对象 `{英文名: 中文名}`；解析失败或数量对不上则该批保留英文名并记录错误，不阻塞后续步骤。成功结果写入 `translations`（source=`llm`），之后所有频道共享。
- 译文只处理“译名”，不改变英文原名。
- 翻译失败不影响刷新：保留英文名；下一轮只对仍缺译文的正常重试（对 LLM 失败名字加有限重试次数，如每次刷新最多试 2 次，避免每轮重复烧钱；可在 `translations` 里记录失败次数与最近尝试时间）。

### 7.6 探测

- 对每个流地址：HTTP GET（跟随重定向，带可配置 User-Agent），只读取响应体前 4KB 即断开，`timeout` 默认 8 秒。
- 判定可用：HTTP 2xx 且响应体（前 4KB，忽略大小写）包含 `#EXTM3U`。不下载分片、不解密，只验证播放列表入口可达。这是已知局限：入口可达不代表实际播放流畅。
- 并发默认 16（`asyncio.Semaphore` + httpx 异步客户端）。
- 结果写入：
  - 成功：`status=ok`、`ever_ok=1`、`consecutive_failures=0`、`last_ok_at=now`、`latency_ms=耗时`、`last_error=NULL`。
  - 失败：`consecutive_failures += 1`；若失败次数 ≥ `failure_threshold`（默认 3）则 `status=failed`，否则保持原状态（原来未知仍为 unknown）。`last_error` 记录简短原因（超时/状态码/不是 m3u8）。
- 进入播放列表的条件：`disabled=0`、未软删除、`ever_ok=1`、`status=ok`（注意只失败 1~2 次的流仍是 `ok`，继续保留）。
- 手动“立即探测”单条流：忽略 TTL 立刻探测一次并更新状态；手动“禁用/启用”流或频道立即生效并触发重新生成播放列表。
- 新流第一次必须探测通过才能进播放列表（`ever_ok=1`）。
- 地区过滤：`exclude_geo_blocked`（默认开）为真时，`is_geo_blocked=1` 的频道不生成播放列表，但仍拉取、翻译、探测并在页面可见（页面标注 geo-blocked）。

### 7.7 播放列表生成

- 路由（无需登录）：
  - `GET /playlist.m3u`：所有已启用地区，按国家分组。
  - `GET /playlist/{cc}.m3u`：指定国家（未启用或未知返回 404）。
- 每个国家内频道按 `name_en` 字母序排序；`group-title` = 国家中文名。
- 每频道选一条“最佳流”：可选条件（`disabled=0`、`ever_ok=1`、`status=ok`）中 `latency_ms` 最小者；相等取 `last_ok_at` 较新者。
- `output_all_streams`（默认关）为开时：每频道每条可用流各输出一条 `#EXTINF`（同频道名，方便播放器回退）。
- 条目示例：
  ```
  #EXTINF:-1 tvg-id="aMJAlbdlzTVVGv" tvg-name="中国国际电视台" tvg-language="zho" group-title="中国",中国国际电视台
  https://example.com/stream.m3u8
  ```
  `tvg-name` 和显示名用最终中文名（无译文时英文原名）；`tvg-id` 用 `nanoid`；`group-title` 用国家中文名。
- 响应头 `Content-Type: application/x-mpegURL; charset=utf-8`、`Cache-Control: no-cache`。

### 7.8 管理页面与 API

- 鉴权：单管理员。`POST /api/auth/login` 校验 `FWTGATE_ADMIN_PASSWORD`，成功后下发 HttpOnly 签名 cookie；其余 `/api/*` 需登录；播放列表路由公开。
- 页面（Vue 3 + Vite + TS，简单表格式管理后台，不做复杂视觉）：
  1. **地区**：所有国家列表（中文名、英文名、频道数、是否已启用、最后拉取状态/时间），可搜索，多选保存。保存后立即触发一轮刷新。
  2. **频道**：按国家、状态（可用/失败/未探测/已禁用）、是否 geo-blocked 过滤；展示英文名、译文（可编辑保存）、国家、状态；展开看每条流 URL、状态、耗时、连续失败次数、最后检查时间、最后错误；操作：立即探测、禁用/启用单条流、禁用/启用频道。
  3. **状态**：当前任务进度、下次计划刷新时间、最近刷新记录（含摘要与错误）、手动刷新按钮。
  4. **设置**：`refresh_interval_hours`（6）、`probe_concurrency`（16）、`probe_timeout_seconds`（8）、`probe_ttl_hours`（6）、`failure_threshold`（3）、`exclude_geo_blocked`（开）、`output_all_streams`（关）、`user_agent`；LLM 配置只展示“已配置/未配置”（值来自环境变量）。
- 主要 API（JSON）：
  - `POST /api/auth/login`、`POST /api/auth/logout`
  - `GET /api/countries`、`PUT /api/countries`（启用列表；保存后入队刷新）
  - `GET /api/channels?country=&status=&q=`、`PATCH /api/channels/{id}`（`name_zh` + `apply_to_same_name` 布尔、`disabled`；`name_zh` 为空表示清除人工译文）
  - `PATCH /api/streams/{id}`（`disabled`）、`POST /api/streams/{id}/probe`
  - `POST /api/refresh`、`GET /api/status`、`GET /api/runs?limit=`
  - `GET /api/settings`、`PUT /api/settings`
- 配置变更（国家、设置）保存接口总是成功返回；随后触发刷新：没有任务在跑就立即启动，有任务在跑就置待刷新标记，当前轮结束后自动补跑一轮（见 7.4）。频道/流禁用、译文修改立即重新生成播放列表（不需要重新拉取）。

### 7.9 调度

- APScheduler 进程内定时任务：每 `refresh_interval_hours` 跑一轮刷新；修改刷新间隔后重建任务。
- 启动时：若 `refresh_runs` 为空（首次）或从未成功过，立即触发一轮；否则等下一个周期。
- 刷新任务与手动刷新共用同一把锁和同一流水线。

## 8. 待实现者决定

- 内置词典的初始词条清单和规模（至少覆盖常见中国台、主要国际新闻台）。
- LLM 提示词措辞与批量大小；对 LLM 失败名字的退避策略细节。
- 页面的具体布局、样式、组件库选型（可不用组件库）。
- 解析上游 JSON 时的日志格式、失败重试间隔常数。
- 测试夹具（可保存一份真实上游样例到 `tests/fixtures/`）。

## 9. 验证方式

- 单元测试：上游条目规范化与校验（含坏数据）、词典/缓存/人工译文优先级、LLM 批量返回解析与失败降级、探测结果状态机（首次通过、连续失败达阈值、成功重置、TTL 判定）、最佳流选择与 M3U 输出格式、国家过滤与 geo-blocked 过滤。
- API/集成测试：用 httpx mock 上游与流地址，跑完整“拉取→翻译→探测→生成”→ 读 `/playlist.m3u` 断言内容；拉取失败时旧数据与旧播放列表保持不变。
- 容器冒烟：`docker compose up` 后用真实上游数据（至少 CN）跑一轮，在页面上看到地区/频道/探测状态，用 VLC 或 curl 验证 `/playlist.m3u`。
