# fwTvGate

English | [简体中文](README.md)

fwTvGate is a self-hosted IPTV playlist (M3U) service that runs in a Docker container on your LAN. It periodically collects channel data from public sources, deduplicates and merges same-name channels across sources, translates English channel names into Chinese, probes every stream URL for availability, and generates publicly served M3U playlists that can be imported directly into a player — with a simple admin UI included.

> fwTvGate **does not proxy, relay, transcode, or store any video stream**. It only curates and outputs playlists pointing to the original stream URLs.

## Features

- **Multi-source ingestion**: `famelack/famelack-data` (country JSON data) + `Collect-IPTV` (`best_sorted.m3u`) + `HerbertHe/iptv-sources` (21 Chinese-related M3U lists). A failure in one source never wipes existing data.
- **Collect → dedupe → verify → generate**: global URL deduplication; same-name channels across sources are merged into one channel by normalized name (including Traditional/Simplified Chinese and quality-suffix handling), and their streams are probed together; unmatched M3U channels are grouped by the source's `group-title`.
- **Availability probing**: every stream is probed concurrently (HTTP 2xx containing `#EXTM3U` counts as OK) with configurable timeout, TTL, and a consecutive-failure threshold so a single network blip won't drop channels; a new stream must pass probing before it enters the playlist.
- **Content filtering**: on-demand content (drama replays, past Spring Festival Gala recordings, etc.) and YouTube links are filtered out automatically; only live TV channels are kept.
- **Chinese translation**: a built-in channel dictionary takes priority; untranslated names go to an OpenAI-compatible LLM endpoint when configured (batched, cached permanently); translations can be edited manually in the admin UI (per channel or applied to same-name channels).
- **M3U playlists**: `/playlist.m3u` (all) and `/playlist/{cc}.m3u` (a single enabled famelack country), grouped by group/country and sorted by name. You can output only the best stream per channel or all available streams.
- **Admin UI**: enable/disable countries; view and filter channels and streams (source, country/M3U group, status, geo-blocked, search); edit translations; disable channels/streams and probe immediately; manual refresh; refresh history and summaries; settings.
- **Single-container delivery**: one image, one port (default 8080), all data in the `/data` volume. Restarts and upgrades preserve configuration, cache, and playlists.

## Quick Start (Docker Compose)

```bash
git clone https://github.com/amoslu/fwTvGate.git
cd fwTvGate
echo 'FWTGATE_ADMIN_PASSWORD=choose-a-strong-password' > .env
docker compose up -d --build
```

Once started:

- Admin UI: `http://localhost:8080`
- Full playlist: `http://localhost:8080/playlist.m3u`
- Single-country playlist: `http://localhost:8080/playlist/cn.m3u`, `/playlist/hk.m3u`, `/playlist/tw.m3u`, etc. (the country must be enabled)

On first start (no successful refresh yet) a refresh runs automatically. CN / HK / TW are enabled by default, and both M3U sources are ingested as well. The status page shows progress during a refresh; the playlist is updated automatically when it finishes.

Stop the service (data stays in `./data`):

```bash
docker compose down
```

## Deploying the Published Image

Create a directory on your server and put `docker-compose.yml` and `.env` in it:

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

`.env`:

```bash
FWTGATE_ADMIN_PASSWORD=choose-a-strong-password
# Optional
# FWTGATE_SECRET=a-long-random-string
# LLM_BASE_URL=https://api.example.com/v1
# LLM_API_KEY=sk-xxxx
# LLM_MODEL=model-name
```

Start it:

```bash
docker compose up -d
```

Or run it directly with `docker run`:

```bash
docker run -d --name fwtvgate \
  --restart unless-stopped \
  -p 8080:8080 \
  -v /opt/fwtvgate/data:/data \
  -e FWTGATE_ADMIN_PASSWORD='choose-a-strong-password' \
  amoslu/fwtvgate:latest
```

### Upgrading

Change the image tag in your compose file (or `docker compose pull` when using `latest`), then:

```bash
docker compose pull
docker compose up -d
```

All data (`fwtvgate.db`, `playlist.m3u`, `secret_key`) lives in the `/data` volume; old databases are migrated automatically at startup. Back up before upgrading if you want to be safe:

```bash
cp -a ./data ./data.bak-$(date +%Y%m%d)
```

## Environment Variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `FWTGATE_ADMIN_PASSWORD` | ✅ | - | Admin login password; container startup fails if unset |
| `FWTGATE_PORT` | | `8080` | Listen port inside the container |
| `FWTGATE_DATA_DIR` | | `/data` | Data directory (database, playlist, secret key) |
| `FWTGATE_SECRET` | | auto-generated | Session signing key; generated on first start and saved to `<data dir>/secret_key` if unset |
| `FWTGATE_WEB_DIR` | | `admin-web/dist` in image | Admin frontend build output directory |
| `FWTGATE_UPSTREAM_BASES` | | built-in GitHub primary + jsDelivr fallback | famelack upstream bases (comma-separated) |
| `LLM_BASE_URL` | | empty | OpenAI-compatible API base URL (e.g. `https://api.openai.com/v1`) |
| `LLM_API_KEY` | | empty | LLM API key |
| `LLM_MODEL` | | empty | LLM model name; LLM translation is enabled only when all three are non-empty |

## Playlist Notes

- Playlist routes are **public**; all other `/api/*` routes require login (single admin, signed HttpOnly cookie).
- Entry format:

  ```text
  #EXTM3U
  #EXTINF:-1 tvg-id="<nanoid>" tvg-name="<Chinese name>" tvg-language="<language>" group-title="<group>",<Chinese name>
  <original stream URL>
  ```

- By default each channel outputs one "best" stream: the lowest-latency stream among those that probed OK (`ever_ok=1` and `status=ok`). With "output all streams" enabled in settings, every usable stream gets its own entry (handy for player fallback).
- Grouping: famelack channels are grouped by the Chinese country name; M3U channels are grouped by the source's `group-title` (appended after country groups).

## Admin Settings

| Setting | Default | Description |
|---|---|---|
| `refresh_interval_hours` | 6 | Scheduled refresh interval (hours) |
| `probe_concurrency` | 16 | Probe concurrency |
| `probe_timeout_seconds` | 8 | Probe timeout (seconds) |
| `probe_ttl_hours` | 6 | Minimum interval before the same stream is probed again (hours) |
| `failure_threshold` | 3 | Consecutive failures before a stream is marked failed |
| `exclude_geo_blocked` | on | Keep geo-blocked channels out of the playlist |
| `output_all_streams` | off | Output all usable streams per channel |
| `user_agent` | `fwTvGate/1.0` | User-Agent used for fetching/probing |

## Local Development

Backend (Python 3.12+, dependency management with [uv](https://docs.astral.sh/uv/)):

```bash
uv sync
uv run pytest -q
uv run uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8080
```

Frontend (Vue 3 + Vite + TypeScript):

```bash
cd admin-web
npm install
npm run build     # outputs to admin-web/dist, served statically by the backend
npm run dev       # dev server (proxies /api to localhost:8080)
```

Build the image:

```bash
docker build -t amoslu/fwtvgate:local .
```

Multi-arch publish (needed when your machine is arm64 and the server is x86_64):

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t amoslu/fwtvgate:latest --push .
```

## Project Structure

```text
app/                 # FastAPI backend
  m3u.py             # M3U source definitions, parsing, filtering, ingestion/merge
  matching.py        # Channel name normalization
  pipeline.py        # Refresh pipeline and refresh manager
  fetcher.py         # Upstream fetching (retries + fallback paths)
  translator.py      # Dictionary / LLM / translation cache
  prober.py          # Stream probing and state machine
  playlist.py        # M3U generation and atomic writes
  api/               # REST API (auth, countries, channels, streams, system, playlist)
  data/              # Built-in channel dictionary and country names
admin-web/           # Vue 3 admin frontend
tests/               # pytest tests
docs/                # Design documents and implementation plans
Dockerfile
docker-compose.yml
```

## Disclaimer

This project is for personal learning, testing, and self-hosting only. All channels and stream URLs come from public sources on the internet; this project does not produce, store, or proxy any media content and is not responsible for upstream content or availability. Please comply with local laws and copyright rules, and do not use it for commercial redistribution or public sharing.

## Donate

If this project has been helpful, consider buying the author a coffee:

- **BTC**: `bc1qg0m805lrzs2xv20kv68a66rkma03yttwy3el4m`
- **USDT (Arbitrum One network)**: `0xB0e01899b616755D96188dC4d61e3086c5CAA955`

Please double-check the address and network before transferring (use Arbitrum One for USDT). Thank you!
