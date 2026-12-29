# 支持上游 `sources.youtube` 设计文档

- 日期：2026-12-29
- 状态：待评审
- 关联：`docs/superpowers/specs/2026-12-25-fwtvgate-design.md`（主设计，本文件只描述增量）

## 1. 意图与背景

上游 `tv/countries/{cc}.json` 的频道条目可能只有 `sources.youtube`（如 TW 37 条中有 29 条、CN 2 条、HK 1 条）、没有 `sources.streams`，也可能两者都有（CN 3 条）。目前 `validate_channel_entries` 要求 `sources.streams` 非空，这些条目被记为不合格并跳过，导致 TW 仅入库 8 条。

目标：让 `sources.youtube` 也入库，并把嵌入链接转换成 IPTV 播放器可识别的普通 URL，出现在播放列表中。

## 2. 目标

- 条目校验：`sources.streams` 与 `sources.youtube` 任一非空即为有效条目；两者都有时都保留。
- YouTube 链接归一化：从常见写法（`/embed/<id>`、`youtu.be/<id>`、`/live/<id>`、`/watch?v=<id>`、`youtube-nocookie.com/embed/<id>`）提取视频 ID，统一输出 `https://www.youtube.com/watch?v=<id>`；无法提取 ID 的链接跳过。
- 探测：按 URL 主机识别 YouTube 流，改用 YouTube oEmbed 接口验证可用性，结果走现有状态机（成功/TTL/连续失败阈值/手动探测），不阻塞刷新。
- 播放列表仍只收探测通过的流；格式不变，YouTube 流的 URL 为转换后的 watch 地址。
- 数据库 schema 不变（无需迁移）；此前被跳过的频道在下一轮刷新时作为新频道入库。

## 3. 非目标

- 不下载/转码/代理 YouTube 视频，不引入 yt-dlp/youtube-dl，不提取临时直链或 m3u8。
- 不处理 `sources` 中除 `streams`、`youtube` 外的其他键。
- 不改管理页面版式与 API 契约；流列表里直接展示转换后的 URL 与探测状态。
- 不改 m3u8 流的探测与播放列表逻辑。

## 4. 反目标（技术上能跑但算失败）

- 无法解析的 YouTube 链接导致整条频道或整轮刷新失败。
- YouTube 探测失败（404/超时/网络错误）阻塞其他流的探测或整轮刷新。
- 引入数据库迁移或破坏已有 m3u8 流数据。

## 5. 约束

- 归一化/识别规则集中在一个小模块（如 `app/youtube.py`），pipeline、prober 共用。
- 识别主机：`youtube.com`、`www.youtube.com`、`m.youtube.com`、`youtube-nocookie.com`、`www.youtube-nocookie.com`、`youtu.be`。
- 探测请求：`GET https://www.youtube.com/oembed?url={watch_url}&format=json`，带现有 `User-Agent`、使用设置里的 `probe_timeout_seconds`；2xx 视为可用并记录延迟；非 2xx 记 `f"http {status}"`，超时 `"timeout"`，网络错误 `"network error"`（与现有错误串一致）。
- 归一化后的 YouTube URL 与其他 URL 一样按 `url_hash` 全局去重、共用 `streams` 行。
- 现有校验规则中 `nanoid`/`name` 等必填项不变。

## 6. 方案选择

- **A. 归一化 + oEmbed 探测（已选）**：统一转成 watch URL；探测按主机分流到 oEmbed，200 为可用，失败计失败次数。保持“只输出已验证可用流”的语义，死链/私密视频会被阈值机制过滤。
- **B. 归一化 + 不探测（入库即视为可用）**：实现最简单，但死链/私密视频永远留在播放列表，违背“只把可用流放播放列表”的反目标，淘汰。
- **C. 探测 embed/watch 页面 HTTP 200**：页面可能对不可用视频也返回 200，准确性不如 oEmbed，淘汰。

## 7. 设计

- `app/pipeline.py` 的 `validate_channel_entries`：`sources.youtube` 为字符串数组，提取视频 ID 并转成 watch URL，拼在 `streams` 之后（保持顺序、去重）；两类来源合并后仍为空才判该条无效。`streams` 数组格式仍输出转换后的 URL 列表，不新增字段。
- `app/youtube.py`：`youtube_video_id(url) -> str | None`、`to_watch_url(url) -> str | None`、`is_youtube_url(url) -> bool`。
- `app/prober.py` 的 `probe_url`：若 URL 是 YouTube 地址，改写 oEmbed 请求并只判 2xx（不检查 `#EXTM3U`）；否则保持现有 m3u8 探测。错误串与状态机不变。
- 其余（入库、TTL、播放列表生成、管理页面、调度）不改。
- 现有测试中把“无 streams 即不合格”的用例改为“无 streams 且无 youtube 才不合格”，并新增 YouTube 归一化、oEmbed 探测成功/404/超时、流水线端到端含 YouTube 频道的播放列表断言。

## 8. 待实现者决定

- `app/youtube.py` 的具体正则/解析写法与 ID 合法性（`[A-Za-z0-9_-]{11}`）。
- oEmbed 2xx 时是否额外校验响应 JSON；测试夹具构造。
- 更新主设计文档时是否附带一句说明（可选）。
