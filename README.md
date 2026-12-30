# fwTvGate

简体中文 | [English](README.en.md)

fwTvGate 是一个部署在内网 Docker 中的 IPTV 播放源（M3U 播放列表）服务：定时从公开源采集频道数据，跨源去重合并同名频道，把英文频道名翻译成中文，探测每条流地址是否可用，最后生成并公开提供可直接导入播放器的 M3U 播放列表，同时附带一个简单的管理后台。

> fwTvGate **不代理、不转发、不转码、不存储任何视频流**，只整理和输出指向原始流地址的播放列表。

## 功能特性

- **多源采集**：`famelack/famelack-data`（按国家/地区的 JSON 数据）+ `Collect-IPTV`（`best_sorted.m3u`）+ `HerbertHe/iptv-sources`（21 个中文相关 M3U 列表）；每路失败互不影响已有数据。
- **采集 → 去重 → 验证 → 生成**：按 URL 全局去重；跨源同名频道自动合并为一条（统一按规范化名匹配，含繁简、画质后缀处理），线路合并后统一探测；未命中的 M3U 频道按源的 `group-title` 分组展示。
- **有效性探测**：并发探测每条流地址（HTTP 2xx 且包含 `#EXTM3U` 视为可用），带可配置超时、TTL 与连续失败阈值保护，避免因一次网络抖动误删频道；新流必须探测通过才会进入播放列表。
- **内容过滤**：自动过滤点播内容（电视剧回放、历年春晚等）与 YouTube 链接，只收直播电视频道。
- **中文翻译**：内置频道词典优先，未命中的新名字在配置了 LLM 时走 OpenAI 兼容接口批量翻译并永久缓存；人工可在页面上修改译文（单频道或应用到同名频道）。
- **M3U 播放列表**：`/playlist.m3u`（全部）与 `/playlist/{cc}.m3u`（单个 famelack 启用地区），按分组/国家输出，频道按名称排序，可选择每频道只输出最佳流或全部可用流。
- **管理页面**：地区启用/禁用、频道与线路查看与筛选（来源、国家/M3U 分组、状态、geo-blocked、搜索）、译文编辑、频道/线路禁用与立即探测、手动刷新、刷新记录与摘要、参数设置。
- **单容器交付**：一个镜像、一个端口（默认 8080），数据全部在 `/data` 卷中，容器重启/升级不丢配置、缓存与播放列表。

## 快速开始（Docker Compose）

```bash
git clone https://github.com/amoslu/fwTvGate.git
cd fwTvGate
echo 'FWTGATE_ADMIN_PASSWORD=改成强密码' > .env
docker compose up -d --build
```

启动后访问：

- 管理页面：`http://localhost:8080`
- 全部播放列表：`http://localhost:8080/playlist.m3u`
- 单地区播放列表：`http://localhost:8080/playlist/cn.m3u`、`/playlist/hk.m3u`、`/playlist/tw.m3u` 等（需该国已启用）

首次启动（无历史成功刷新记录）会自动跑一轮刷新；默认启用 CN / HK / TW，并附带采集两个 M3U 源。刷新期间状态页会显示进度，完成后播放列表自动更新。

停止服务（数据保留在 `./data`）：

```bash
docker compose down
```

## 使用已发布的镜像部署

在服务器上新建目录，放入 `docker-compose.yml` 与 `.env`：

```yaml
services:
  fwtvgate:
    image: amoslu/fwtvgate:latest
    ports:
      - "8080:8080"
    environment:
      FWTGATE_ADMIN_PASSWORD: ${FWTGATE_ADMIN_PASSWORD:?set FWTGATE_ADMIN_PASSWORD}
      FWTGATE_SECRET: ${FWTGATE_SECRET:-}
      LLM_BASE_URL: ${LLM_BASE_URL:-}
      LLM_API_KEY: ${LLM_API_KEY:-}
      LLM_MODEL: ${LLM_MODEL:-}
    volumes:
      - ./data:/data
    restart: unless-stopped
```

`.env`：

```bash
FWTGATE_ADMIN_PASSWORD=改成强密码
# 可选
# FWTGATE_SECRET=随机长字符串
# LLM_BASE_URL=https://api.example.com/v1
# LLM_API_KEY=sk-xxxx
# LLM_MODEL=模型名称
```

启动：

```bash
docker compose up -d
```

也可以直接 `docker run`：

```bash
docker run -d --name fwtvgate \
  --restart unless-stopped \
  -p 8080:8080 \
  -v /opt/fwtvgate/data:/data \
  -e FWTGATE_ADMIN_PASSWORD='改成强密码' \
  amoslu/fwtvgate:latest
```

### 升级

修改 compose 中的镜像 tag（或使用 `latest` 后 `docker compose pull`），然后：

```bash
docker compose pull
docker compose up -d
```

数据（`fwtvgate.db`、`playlist.m3u`、`secret_key`）都在 `/data` 卷中；旧数据库启动时会自动迁移。升级前可备份：

```bash
cp -a ./data ./data.bak-$(date +%Y%m%d)
```

## 环境变量

| 变量 | 必填 | 默认值 | 说明 |
|---|---|---|---|
| `FWTGATE_ADMIN_PASSWORD` | ✅ | - | 管理页登录密码；未设置时容器启动失败 |
| `FWTGATE_PORT` | | `8080` | 容器内监听端口 |
| `FWTGATE_DATA_DIR` | | `/data` | 数据目录（数据库、播放列表、密钥） |
| `FWTGATE_SECRET` | | 自动生成 | 会话签名密钥；未设置时首次启动生成并保存到 `数据目录/secret_key` |
| `FWTGATE_WEB_DIR` | | 镜像内 `admin-web/dist` | 管理前端构建产物目录 |
| `FWTGATE_UPSTREAM_BASES` | | 内置 GitHub 主地址 + jsDelivr 备用 | famelack 上游基址（逗号分隔） |
| `LLM_BASE_URL` | | 空 | OpenAI 兼容接口地址（如 `https://api.openai.com/v1`） |
| `LLM_API_KEY` | | 空 | LLM API Key |
| `LLM_MODEL` | | 空 | LLM 模型名；与上两项同时非空才启用 LLM 翻译 |

## 播放列表说明

- 播放列表路由**无需鉴权**，其余 `/api/*` 需要登录（单管理员，HttpOnly 签名 cookie）。
- 条目格式：

  ```text
  #EXTM3U
  #EXTINF:-1 tvg-id="<nanoid>" tvg-name="<中文名>" tvg-language="<语言>" group-title="<分组>",<中文名>
  <原始流地址>
  ```

- 每个频道默认选一条“最佳流”：在已探测可用（`ever_ok=1` 且 `status=ok`）的流里取延迟最低者；设置里打开“输出全部线路”后，每条可用流各输出一条（方便播放器回退）。
- 分组：famelack 频道按国家中文名分组，M3U 频道按源的 `group-title` 分组（放在国家分组之后）。

## 管理后台设置项

| 设置 | 默认 | 说明 |
|---|---|---|
| `refresh_interval_hours` | 6 | 定时刷新间隔（小时） |
| `probe_concurrency` | 16 | 探测并发数 |
| `probe_timeout_seconds` | 8 | 探测超时（秒） |
| `probe_ttl_hours` | 6 | 同一流两次探测的最小间隔（小时） |
| `failure_threshold` | 3 | 连续失败多少次后判定为失效 |
| `exclude_geo_blocked` | 开 | 不把 geo-blocked 频道放入播放列表 |
| `output_all_streams` | 关 | 每频道输出全部可用线路 |
| `user_agent` | `fwTvGate/1.0` | 探测/拉取使用的 User-Agent |

## 本地开发

后端（Python 3.12+，依赖管理用 [uv](https://docs.astral.sh/uv/)）：

```bash
uv sync
uv run pytest -q
uv run uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080
```

前端（Vue 3 + Vite + TypeScript）：

```bash
cd admin-web
npm install
npm run build     # 产物在 admin-web/dist，由后端静态托管
npm run dev       # 开发模式（代理 /api 到 localhost:8080）
```

构建镜像：

```bash
docker build -t amoslu/fwtvgate:local .
```

多架构发布（本机为 arm64、服务器为 x86_64 时需要）：

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t amoslu/fwtvgate:latest --push .
```

## 项目结构

```text
app/                 # FastAPI 后端
  m3u.py             # M3U 源定义、解析、过滤、入库合并
  matching.py        # 频道名归一化
  pipeline.py        # 刷新流水线与刷新管理器
  fetcher.py         # 上游拉取（重试 + 备用路径）
  translator.py      # 词典 / LLM / 译文缓存
  prober.py          # 流探测与状态机
  playlist.py        # M3U 生成与原子写入
  api/               # REST API（鉴权、地区、频道、流、系统、播放列表）
  data/              # 内置词典与国家名称表
admin-web/           # Vue 3 管理前端
tests/               # pytest 测试
docs/                # 设计文档与实现计划
Dockerfile
docker-compose.yml
```

## 免责声明

本项目仅用于个人学习、测试与自用。所有频道与流地址均来自互联网公开数据源，本项目不生产、不存储、不代理任何媒体内容，不对上游内容及可用性负责。请遵守当地法律法规与版权要求，不要用于商业传播或公开分发。

## Donate

如果这个项目对你有帮助，欢迎请作者喝杯咖啡：

- **BTC**：`bc1qg0m805lrzs2xv20kv68a66rkma03yttwy3el4m`
- **USDT（Arbitrum One 网络）**：`0xB0e01899b616755D96188dC4d61e3086c5CAA955`

转账前请核对地址与网络（USDT 请选择 Arbitrum One）。感谢支持！
