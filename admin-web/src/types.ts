export type FetchStatus = "never" | "ok" | "error";
export type TranslationSource = "none" | "dict" | "llm" | "manual";
export type StreamStatus = "unknown" | "ok" | "failed";
export type ChannelStatus = "ok" | "failed" | "unknown" | "disabled";

export interface Country {
  code: string;
  name_en: string;
  name_zh: string;
  channel_count: number;
  enabled: boolean;
  last_fetched_at: string | null;
  fetch_status: FetchStatus;
}

export interface Stream {
  id: number;
  url: string;
  disabled: boolean;
  status: StreamStatus;
  consecutive_failures: number;
  ever_ok: boolean;
  last_checked_at: string | null;
  last_ok_at: string | null;
  latency_ms: number | null;
  last_error: string | null;
}

export interface Channel {
  id: number;
  nanoid: string;
  country: string;
  name_en: string;
  name_zh: string;
  name_zh_manual: string | null;
  translation_source: TranslationSource;
  languages: string[];
  is_geo_blocked: boolean;
  disabled: boolean;
  source: "famelack" | "m3u";
  group_title: string | null;
  status: ChannelStatus;
  streams: Stream[];
}

export interface ChannelGroup {
  title: string;
  channel_count: number;
}

export interface RunSummary {
  run_id: number;
  status: string;
  trigger: string;
  countries_fetched: number;
  countries_failed: string[];
  ingest: {
    added: number;
    updated: number;
    removed: number;
    skipped: number;
  };
  translation: {
    missing: number;
    translated: number;
    failed: number;
    skipped: number;
  };
  probe: {
    checked: number;
    ok: number;
    failed: number;
  };
  m3u?: {
    feeds_ok: number;
    feeds_failed: string[];
    entries: number;
    filtered_vod: number;
    filtered_youtube: number;
    filtered_invalid: number;
    created: number;
    merged: number;
    removed_channels: number;
    links_added: number;
  };
  playlist_bytes: number;
  errors: string[];
}

export interface Run {
  id: number;
  trigger: string;
  started_at: string;
  finished_at: string | null;
  status: string;
  summary: RunSummary | null;
  error: string | null;
}

export interface StatusPayload {
  running: boolean;
  pending: boolean;
  current_trigger: string | null;
  current_started_at: string | null;
  next_run_at: string | null;
  last_run: Run | null;
}

export interface Settings {
  refresh_interval_hours: number;
  probe_concurrency: number;
  probe_timeout_seconds: number;
  probe_ttl_hours: number;
  failure_threshold: number;
  exclude_geo_blocked: boolean;
  output_all_streams: boolean;
  user_agent: string;
  llm_configured: boolean;
}
