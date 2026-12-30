<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";

import { api, ApiError } from "../api";
import type { Run, StatusPayload } from "../types";

const status = ref<StatusPayload | null>(null);
const runs = ref<Run[]>([]);
const loading = ref(false);
const refreshing = ref(false);
const error = ref("");
const message = ref("");

const triggerLabels: Record<string, string> = {
  manual: "手动",
  schedule: "定时",
  config: "配置变更",
  queued: "排队",
};

const runStatusLabels: Record<string, string> = {
  running: "运行中",
  success: "成功",
  partial: "部分成功",
  failed: "失败",
};

const runState = computed(() => {
  const s = status.value;
  if (!s) return "—";
  if (s.running) return "运行中";
  if (s.pending) return "待刷新";
  return "空闲";
});

const lastRun = computed(() => status.value?.last_run ?? null);
const m3uSummary = computed(() => lastRun.value?.summary?.m3u ?? null);

function triggerLabel(value: string | null): string {
  if (!value) return "—";
  return triggerLabels[value] ?? value;
}

function runStatusLabel(value: string): string {
  return runStatusLabels[value] ?? value;
}

function formatTime(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  const pad = (n: number) => String(n).padStart(2, "0");
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
  );
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function errorText(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

function runErrors(run: Run): string[] {
  if (run.summary && run.summary.errors.length > 0) {
    return run.summary.errors;
  }
  return run.error ? [run.error] : [];
}

function summaryText(run: Run): string {
  const s = run.summary;
  if (!s) {
    if (run.status === "running") return "运行中…";
    return run.error ?? "—";
  }
  const parts = [
    `拉取 ${s.countries_fetched} 国`,
    `新增 ${s.ingest.added}/更新 ${s.ingest.updated}/移除 ${s.ingest.removed}`,
    `翻译 ${s.translation.translated}（失败 ${s.translation.failed}）`,
    `探测 ${s.probe.checked}（可用 ${s.probe.ok}/失败 ${s.probe.failed}）`,
    `播放列表 ${formatBytes(s.playlist_bytes)}`,
  ];
  if (s.countries_failed.length > 0) {
    parts.push(`失败国家：${s.countries_failed.join(", ")}`);
  }
  const errors = runErrors(run);
  if (errors.length > 0) {
    parts.push(`错误：${errors.join("; ")}`);
  }
  return parts.join("；");
}

let timer: number | undefined;
let inFlight = false;

async function load(showSpinner = false) {
  if (inFlight) return;
  inFlight = true;
  if (showSpinner) loading.value = true;
  try {
    const [nextStatus, nextRuns] = await Promise.all([
      api<StatusPayload>("/api/status"),
      api<Run[]>("/api/runs?limit=20"),
    ]);
    status.value = nextStatus;
    runs.value = nextRuns;
    error.value = "";
  } catch (e) {
    error.value = errorText(e, "加载运行状态失败");
  } finally {
    inFlight = false;
    if (showSpinner) loading.value = false;
  }
}

async function refresh() {
  refreshing.value = true;
  error.value = "";
  message.value = "";
  try {
    await api<{ status: string }>("/api/refresh", { method: "POST" });
    message.value = "已触发刷新";
    await load();
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      message.value = "刷新进行中";
    } else {
      error.value = errorText(e, "触发刷新失败");
    }
  } finally {
    refreshing.value = false;
  }
}

onMounted(() => {
  void load(true);
  timer = window.setInterval(() => {
    void load();
  }, 5000);
});

onUnmounted(() => {
  if (timer !== undefined) {
    window.clearInterval(timer);
    timer = undefined;
  }
});
</script>

<template>
  <section class="status">
    <div class="toolbar">
      <h1>状态</h1>
      <button type="button" :disabled="refreshing" @click="refresh">
        {{ refreshing ? "刷新中…" : "立即刷新" }}
      </button>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="message" class="message">{{ message }}</p>

    <dl class="overview">
      <dt>运行状态</dt>
      <dd :class="status?.running ? 'state-running' : undefined">
        {{ runState }}
      </dd>
      <dt>当前触发</dt>
      <dd>{{ triggerLabel(status?.current_trigger ?? null) }}</dd>
      <dt>开始时间</dt>
      <dd>{{ formatTime(status?.current_started_at ?? null) }}</dd>
      <dt>下次计划刷新</dt>
      <dd>{{ formatTime(status?.next_run_at ?? null) }}</dd>
    </dl>

    <h2>最近一次运行</h2>
    <div v-if="lastRun" class="latest">
      <dl>
        <dt>触发</dt>
        <dd>{{ triggerLabel(lastRun.trigger) }}</dd>
        <dt>状态</dt>
        <dd :class="`run-${lastRun.status}`">
          {{ runStatusLabel(lastRun.status) }}
        </dd>
        <dt>开始时间</dt>
        <dd>{{ formatTime(lastRun.started_at) }}</dd>
        <dt>结束时间</dt>
        <dd>{{ formatTime(lastRun.finished_at) }}</dd>
        <template v-if="lastRun.summary">
          <dt>拉取国家</dt>
          <dd>
            成功 {{ lastRun.summary.countries_fetched }}
            <template v-if="lastRun.summary.countries_failed.length > 0">
              ，失败：{{ lastRun.summary.countries_failed.join(", ") }}
            </template>
          </dd>
          <dt>入库（新增/更新/移除/跳过）</dt>
          <dd>
            {{ lastRun.summary.ingest.added }} /
            {{ lastRun.summary.ingest.updated }} /
            {{ lastRun.summary.ingest.removed }} /
            {{ lastRun.summary.ingest.skipped }}
          </dd>
          <dt>翻译（缺失/已译/失败/跳过）</dt>
          <dd>
            {{ lastRun.summary.translation.missing }} /
            {{ lastRun.summary.translation.translated }} /
            {{ lastRun.summary.translation.failed }} /
            {{ lastRun.summary.translation.skipped }}
          </dd>
          <dt>探测（检查/可用/失败）</dt>
          <dd>
            {{ lastRun.summary.probe.checked }} /
            {{ lastRun.summary.probe.ok }} /
            {{ lastRun.summary.probe.failed }}
          </dd>
          <dt>播放列表大小</dt>
          <dd>{{ formatBytes(lastRun.summary.playlist_bytes) }}</dd>
          <template v-if="m3uSummary">
            <dt>M3U 源</dt>
            <dd>
              成功 {{ m3uSummary.feeds_ok }}
              <template v-if="m3uSummary.feeds_failed.length > 0">
                ，失败：{{ m3uSummary.feeds_failed.join(", ") }}
              </template>
              ；条目 {{ m3uSummary.entries }}（过滤 vod
              {{ m3uSummary.filtered_vod }} / youtube
              {{ m3uSummary.filtered_youtube }} / invalid
              {{ m3uSummary.filtered_invalid }}）；新建
              {{ m3uSummary.created }} / 合并 {{ m3uSummary.merged }} /
              移除 {{ m3uSummary.removed_channels }}；新增线路
              {{ m3uSummary.links_added }}
            </dd>
          </template>
        </template>
        <template v-if="runErrors(lastRun).length > 0">
          <dt>错误</dt>
          <dd>
            <ul class="errors">
              <li v-for="(err, i) in runErrors(lastRun)" :key="i">
                {{ err }}
              </li>
            </ul>
          </dd>
        </template>
      </dl>
    </div>
    <p v-else-if="!loading" class="empty">暂无运行记录</p>

    <h2>最近刷新记录</h2>
    <table>
      <thead>
        <tr>
          <th>触发</th>
          <th>状态</th>
          <th>开始时间</th>
          <th>结束时间</th>
          <th>摘要</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="run in runs" :key="run.id">
          <td>{{ triggerLabel(run.trigger) }}</td>
          <td :class="`run-${run.status}`">{{ runStatusLabel(run.status) }}</td>
          <td>{{ formatTime(run.started_at) }}</td>
          <td>{{ formatTime(run.finished_at) }}</td>
          <td class="summary">{{ summaryText(run) }}</td>
        </tr>
        <tr v-if="!loading && runs.length === 0">
          <td colspan="5" class="empty">暂无记录</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<style scoped>
.toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}

.toolbar h1 {
  margin: 0;
  font-size: 20px;
}

h2 {
  margin: 20px 0 8px;
  font-size: 16px;
}

dl {
  display: grid;
  grid-template-columns: 180px 1fr;
  gap: 6px 12px;
  margin: 0;
}

dt {
  color: #666;
}

dd {
  margin: 0;
}

.overview {
  margin-bottom: 12px;
}

.latest {
  padding: 10px 12px;
  border: 1px solid #e5e5e5;
  border-radius: 4px;
}

.errors {
  margin: 0;
  padding-left: 18px;
  color: #c00;
  word-break: break-all;
}

table {
  width: 100%;
  border-collapse: collapse;
}

th,
td {
  padding: 6px 8px;
  border-bottom: 1px solid #e5e5e5;
  text-align: left;
  vertical-align: top;
}

th {
  background: #f7f7f7;
  font-weight: 600;
}

.summary {
  word-break: break-all;
}

.state-running {
  color: #070;
  font-weight: 600;
}

.run-success {
  color: #070;
}

.run-partial {
  color: #b60;
}

.run-failed {
  color: #c00;
}

.run-running {
  color: #06c;
}

.empty {
  text-align: center;
  color: #888;
}

.error {
  color: #c00;
}

.message {
  color: #070;
}
</style>
