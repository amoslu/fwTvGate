# sources.youtube 支持实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 让上游 `sources.youtube` 的频道入库，链接归一化为 `https://www.youtube.com/watch?v=<ID>`，并用 YouTube oEmbed 接口探测可用性，最终进入 M3U 播放列表。

**Architecture:** 新增纯函数模块 `app/youtube.py` 负责 YouTube 主机识别、ID 提取与 watch URL 归一化；`app/pipeline.py` 的校验器合并 `sources.streams` 与转换后的 `sources.youtube`；`app/prober.py` 的 `probe_url` 按主机分流，YouTube 流改请求 oEmbed（2xx 即可用），其余逻辑（入库、TTL、失败阈值、播放列表、管理页面）不变。

**Tech Stack:** Python 3.12+、httpx、stdlib `urllib.parse`/`re`、pytest + pytest-asyncio。

**Spec:** `docs/superpowers/specs/2026-12-29-youtube-sources-design.md`

## Global Constraints

- 不新增依赖；不改数据库 schema、不加迁移；不改播放列表格式与 API 契约。
- YouTube 主机集合：`youtube.com`、`www.youtube.com`、`m.youtube.com`、`music.youtube.com`、`youtube-nocookie.com`、`www.youtube-nocookie.com`、`youtu.be`（比较时忽略大小写）。
- 视频 ID 必须匹配 `^[A-Za-z0-9_-]{11}$`；归一化输出固定为 `https://www.youtube.com/watch?v=<id>`。
- 支持写法：`/watch?v=<id>`、`/embed/<id>`、`/live/<id>`、`youtu.be/<id>`（`youtube-nocookie.com/embed/<id>` 同样适用）。
- oEmbed 探测：`GET https://www.youtube.com/oembed`，查询参数 `url=<watch_url>`、`format=json`，带设置里的 `User-Agent`，超时用 `probe_timeout_seconds`；任意 2xx 即可用（不检查 `#EXTM3U`）；错误串复用 `f"http {status}"`、`"timeout"`、`"network error"`、`"invalid url"`。
- 探测结果走现有 `apply_probe_result` 状态机（T 失败阈值等），任何探测失败都不能抛出或中断刷新。
- 每个任务一次提交；测试命令 `uv run pytest`（1 条已知第三方 Starlette/httpx 弃用警告可接受）。
- 不可解析的 YouTube 链接被丢弃；条目在两来源合并后仍无可用 URL 才判不合格（记入 `skipped`），不能让整份文件失败。

## Review Focus

以下场景容易漏测，各自归属任务内已落成测试：

1. **YouTube 链接出现在 `sources.streams` 里**（而非 `youtube` 字段）：探测按主机识别，仍走 oEmbed 而不是 m3u8 检查。（Task 3）
2. **`sources.youtube` 含非法/非 YouTube 链接**：含合法 `streams` 的条目仍有效、非法项静默丢弃；两来源都无效条目才进入 `skipped`。（Task 2）
3. **两个频道引用同一 YouTube ID**（不同写法如 embed 与 youtu.be）：归一化后同 URL、`streams` 只有一行、只探测一次、两频道共享状态。（Task 2、3）
4. **oEmbed 返回 404/超时/网络错误**：按普通失败计数并受阈值保护，不抛出、不中断整轮刷新；连续失败达阈值后从播放列表消失。（Task 3）
5. **URL 写法变体**：大写主机、带 `&t=30` 等额外查询参数、`youtu.be`、`/live/`、`/embed/`、nocookie；ID 长度/字符不合法的链接返回 `None`。（Task 1）

---

### Task 1: YouTube URL 解析与归一化模块

**Files:**
- Create: `app/youtube.py`
- Test: `tests/test_youtube.py`

**Interfaces:**
- Produces:
  - `youtube_video_id(url: str) -> str | None`：URL 的 scheme 须为 `http`/`https`（大小写不敏感），host（小写，去端口）在主机集合内才继续；提取 ID 并校验 `[A-Za-z0-9_-]{11}`，否则返回 `None`。
  - `to_watch_url(url: str) -> str | None`：`id = youtube_video_id(url)`；有则返回 `f"https://www.youtube.com/watch?v={id}"`，否则 `None`。
  - `is_youtube_url(url: str) -> bool`：scheme 为 http/https 且 host（小写，去端口）属于 YouTube 主机集合（不要求 ID 合法）。

- [ ] **Step 1: 写失败测试**

`tests/test_youtube.py`：

```python
import pytest
from app.youtube import is_youtube_url, to_watch_url, youtube_video_id

VID = "AEBeWMM1atA"
WATCH = f"https://www.youtube.com/watch?v={VID}"

@pytest.mark.parametrize("url", [
    WATCH,
    f"https://www.youtube.com/watch?v={VID}&t=30s",
    f"https://www.youtube-nocookie.com/embed/{VID}",
    f"https://youtube.com/embed/{VID}?autoplay=1",
    f"https://www.youtube.com/live/{VID}",
    f"https://youtu.be/{VID}?si=xyz",
    f"HTTPS://WWW.YOUTUBE.COM/watch?v={VID}",
    f"https://m.youtube.com/watch?v={VID}",
])
def test_watch_url_variants_normalize(url):
    assert youtube_video_id(url) == VID
    assert to_watch_url(url) == WATCH

@pytest.mark.parametrize("url", [
    "http://example.com/watch?v=AEBeWMM1atA",
    "https://www.youtube.com/watch?v=short",
    "https://www.youtube.com/watch?v=" + "A" * 12,
    "https://www.youtube.com/watch?v=AEBeWMM1at!",
    "https://www.youtube.com/",
    "https://youtu.be/",
    "https://www.youtube.com/embed/",
    "not a url",
    "",
])
def test_invalid_urls_return_none(url):
    assert to_watch_url(url) is None

def test_is_youtube_url_checks_host_only():
    assert is_youtube_url("https://www.youtube.com/watch?v=bad") is True
    assert is_youtube_url("https://youtu.be/whatever") is True
    assert is_youtube_url("https://www.youtube-nocookie.com/embed/x") is True
    assert is_youtube_url("http://example.com/youtube.com/watch?v=" + VID) is False
    assert is_youtube_url("ftp://www.youtube.com/watch?v=" + VID) is False
    assert is_youtube_url("not a url") is False
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_youtube.py -v`
Expected: FAIL（`ModuleNotFoundError: No module named 'app.youtube'`）

- [ ] **Step 3: 实现 `app/youtube.py`**

用 `urllib.parse.urlparse` 解析；host 取 `parsed.hostname`（自动小写、去端口）。`youtu.be` 取 path 第一个非空段；其余 host 在 path 为 `/watch` 时取 query `v`，path 匹配 `^/(embed|live)/([^/]+)` 时取该段。所有候选复用 `_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")` 校验。`is_youtube_url` 只查 scheme/host 集合（scheme 小写 in `{"http", "https"}`）。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_youtube.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add app/youtube.py tests/test_youtube.py
git commit -m "feat: YouTube 链接识别、ID 提取与 watch URL 归一化"
```

---

### Task 2: 条目校验合并 `sources.youtube`

**Files:**
- Modify: `app/pipeline.py`（`_validate_channel_entry`，约 64-93 行）
- Test: `tests/test_ingest.py`

**Interfaces:**
- Consumes: `app.youtube.to_watch_url(url: str) -> str | None`
- Produces: `validate_channel_entries(data) -> tuple[list[dict], int]` 行为扩展（签名与返回结构不变）：对每个条目，`streams = _clean_streams(sources.get("streams"))`；把 `_clean_streams(sources.get("youtube"))` 中每个 URL 经 `to_watch_url` 转换（`None` 丢弃），按出现顺序追加到 `streams` 后并按整串去重；合并结果为空才返回 `None`（记入 `skipped`）。输出条目的 `streams` 列表即合并后的列表。

- [ ] **Step 1: 写失败测试（追加到 `tests/test_ingest.py`）**

```python
def test_validate_entries_accepts_youtube_only_and_mixed():
    data = [
        {"nanoid": "yt1", "name": "YT Only", "sources": {"youtube": ["https://www.youtube-nocookie.com/embed/AEBeWMM1atA"]}},
        {"nanoid": "mix", "name": "Mixed",
         "sources": {"streams": ["http://a.m3u8"], "youtube": [
             "https://youtu.be/AEBeWMM1atA",
             "https://www.youtube-nocookie.com/embed/AEBeWMM1atA",  # 与上一项归一化后相同
             "https://example.com/not-youtube",
             "https://www.youtube.com/watch?v=bad",
         ]}},
        {"nanoid": "bad", "name": "Only Bad YouTube", "sources": {"youtube": ["https://www.youtube.com/watch?v=bad"]}},
    ]
    entries, skipped = validate_channel_entries(data)
    assert skipped == 1
    assert entries[0]["streams"] == ["https://www.youtube.com/watch?v=AEBeWMM1atA"]
    assert entries[1]["streams"] == ["http://a.m3u8", "https://www.youtube.com/watch?v=AEBeWMM1atA"]
```

再补一条：`sources.youtube` 为非列表（如字符串 `"x"`）或元素非字符串时按空处理，不抛异常；两频道用不同写法指向同一 ID，经 `validate_channel_entries` 后 `streams` 值相同（为 Task 3 的共享流去重做铺垫）。

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_ingest.py -v`
Expected: 新测试 FAIL（youtube-only 条目当前被判无效，`skipped == 3` 等）

- [ ] **Step 3: 修改 `app/pipeline.py` 的 `_validate_channel_entry`**

`from app.youtube import to_watch_url`；按 Interfaces 描述合并、去重；其余字段校验（`nanoid`、`name`、`languages`、`is_geo_blocked`）不变。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_ingest.py -v`
Expected: 全部 PASS（原有测试无需改动即通过）

- [ ] **Step 5: Commit**

```bash
git add app/pipeline.py tests/test_ingest.py
git commit -m "feat: 频道校验接纳 sources.youtube 并归一化为 watch URL"
```

---

### Task 3: YouTube oEmbed 探测与流水线端到端

**Files:**
- Modify: `app/prober.py`（`probe_url`）
- Test: `tests/test_prober.py`, `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `app.youtube.is_youtube_url(url: str) -> bool`、`app.youtube.youtube_video_id(url: str) -> str | None`
- Produces: `probe_url(url, client, *, timeout, user_agent, max_bytes=4096) -> ProbeResult` 行为扩展（签名不变）：
  - 若 `is_youtube_url(url)`：取 `video_id = youtube_video_id(url)`，为 `None` 时直接返回 `ProbeResult(False, None, "invalid url", now_iso())`（不发请求）；否则请求 `client.stream("GET", "https://www.youtube.com/oembed", params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"}, headers={"User-Agent": user_agent}, timeout=timeout, follow_redirects=True)`；2xx → 成功（`latency_ms` 非负、`error=None`），非 2xx → `f"http {status}"`；不读取/不检查响应体；异常映射与现有实现一致（`TimeoutException`/`TimeoutError` → `"timeout"`，`httpx.InvalidURL` → `"invalid url"`，`httpx.HTTPError` → `"network error"`）。
  - 非 YouTube URL 走现有 m3u8 逻辑，行为不变。

- [ ] **Step 1: 写失败测试**

`tests/test_prober.py` 追加：

```python
async def test_probe_url_youtube_uses_oembed():
    seen = []
    def handler(req):
        seen.append(req)
        assert req.url.host == "www.youtube.com"
        assert req.url.path == "/oembed"
        assert req.url.params["url"] == "https://www.youtube.com/watch?v=AEBeWMM1atA"
        assert req.url.params["format"] == "json"
        assert req.headers["user-agent"] == "ua"
        return httpx.Response(200, json={"title": "x"})  # 无 #EXTM3U 也应通过
    client = make_client(handler)
    r = await probe_url("https://www.youtube-nocookie.com/embed/AEBeWMM1atA", client, timeout=1, user_agent="ua")
    assert r.ok and r.error is None and isinstance(r.latency_ms, int) and r.latency_ms >= 0
    assert len(seen) == 1

async def test_probe_url_youtube_errors():
    def handler(req):
        if req.url.params.get("url", "").endswith("missing0000"):
            return httpx.Response(404)
        if req.url.params.get("url", "").endswith("slow0000000"):
            raise httpx.ReadTimeout("slow")
        raise AssertionError("unexpected")
    client = make_client(handler)
    r404 = await probe_url("https://www.youtube.com/watch?v=missing0000", client, timeout=1, user_agent="ua")
    assert r404.ok is False and r404.error == "http 404" and r404.latency_ms is None
    rt = await probe_url("https://www.youtube.com/watch?v=slow0000000", client, timeout=1, user_agent="ua")
    assert rt.ok is False and rt.error == "timeout"

async def test_probe_url_youtube_invalid_id_no_request():
    def handler(req):
        raise AssertionError("invalid YouTube ID should not reach transport")
    r = await probe_url("https://www.youtube.com/watch?v=bad", make_client(handler), timeout=1, user_agent="ua")
    assert r.ok is False and r.error == "invalid url"
```

（上面两个测试的 ID 都正好 11 个字符：`missing0000` 11 位、`slow0000000` 11 位；`bad` 不是。）

`tests/test_pipeline.py` 追加端到端测试（使用现有 `PipelineHarness`）：

```python
YT_ID = "AEBeWMM1atA"
YT_WATCH = f"https://www.youtube.com/watch?v={YT_ID}"

async def test_youtube_only_channel_is_probed_and_in_playlist(tmp_path):
    h = PipelineHarness(
        tmp_path,
        countries_payload={"cn": [
            channel("cctv1", "CCTV-1", CCTV_STREAM),
            {"nanoid": "yt1", "name": "YouTube Only TV", "sources": {"youtube": [
                f"https://www.youtube-nocookie.com/embed/{YT_ID}"]}},
            {"nanoid": "yt2", "name": "Shared YT", "sources": {"youtube": [
                f"https://youtu.be/{YT_ID}"]}},
            {"nanoid": "ytdead", "name": "Dead YT TV", "sources": {"youtube": [
                "https://www.youtube.com/embed/DEADDEADDEA"]}},
        ]},
        streams={},
    )
    def probe_handler(req):
        h.probe_calls.append(str(req.url))
        if req.url.host == "www.youtube.com" and req.url.path == "/oembed":
            if req.url.params["url"] == YT_WATCH:
                return httpx.Response(200, json={"title": "x"})
            return httpx.Response(404)
        if str(req.url) == CCTV_STREAM:
            return httpx.Response(200, text="#EXTM3U\n")
        return httpx.Response(404)
    h.probe_client = make_client(probe_handler)

    summary = await h.run(trigger="manual")

    assert summary["status"] == "success"
    assert summary["ingest"]["added"] == 4
    rows = h.query("SELECT url, ever_ok, status FROM streams WHERE url LIKE 'https://www.youtube.com/watch%'")
    assert [(r["url"], r["ever_ok"], r["status"]) for r in rows] == [(YT_WATCH, 1, "ok")]
    # 同 ID 的两个频道共享同一条流，只探测一次 oEmbed
    oembed_calls = [u for u in h.probe_calls if "/oembed" in u]
    assert len(oembed_calls) == 1
    playlist = h.playlist_path().read_text(encoding="utf-8")
    assert YT_WATCH in playlist and "DEADDEADDEA" not in playlist
    entries = [line for line in playlist.splitlines() if line.startswith("#EXTINF")]
    assert sum("YouTube Only TV" in line for line in entries) == 1
    assert sum("Shared YT" in line for line in entries) == 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `uv run pytest tests/test_prober.py tests/test_pipeline.py -v`
Expected: 新测试 FAIL（YouTube URL 当前请求原地址并报错 / 死链进不了 playlist 等断言不成立）

- [ ] **Step 3: 修改 `app/prober.py` 的 `probe_url`**

在函数开头按 Interfaces 分流 YouTube 分支（可抽 `_probe_youtube` 私有大辅助函数）；保留现有 m3u8 分支逻辑与错误串。

- [ ] **Step 4: 运行测试确认通过**

Run: `uv run pytest tests/test_prober.py tests/test_pipeline.py -v` 然后 `uv run pytest -q`
Expected: 全部 PASS（仅剩 1 条已知第三方 Starlette/httpx 警告）

- [ ] **Step 5: Commit**

```bash
git add app/prober.py tests/test_prober.py tests/test_pipeline.py
git commit -m "feat: YouTube 流改用 oEmbed 探测并接入刷新流水线"
```
