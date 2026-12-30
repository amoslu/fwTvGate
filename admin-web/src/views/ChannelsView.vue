<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";

import { api, ApiError } from "../api";
import type {
  Channel,
  ChannelGroup,
  ChannelStatus,
  Country,
  Stream,
  StreamStatus,
} from "../types";

const countries = ref<Country[]>([]);
const groups = ref<ChannelGroup[]>([]);
const channels = ref<Channel[]>([]);

const filterCountry = ref("");
const filterGroup = ref("");
const filterStatus = ref("");
const filterQ = ref("");
const filterGeo = ref("");

const loading = ref(false);
const busy = ref(false);
const error = ref("");
const message = ref("");

// Inline translation drafts and the "apply to same-name channels" flag per channel.
const drafts = reactive<Record<number, string>>({});
const applySame = reactive<Record<number, boolean>>({});
const expanded = ref<number[]>([]);

const channelStatusLabels: Record<ChannelStatus, string> = {
  ok: "可用",
  failed: "失败",
  unknown: "未知",
  disabled: "已禁用",
};

const streamStatusLabels: Record<StreamStatus, string> = {
  ok: "可用",
  failed: "失败",
  unknown: "未知",
};

function errorText(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

function formatTime(value: string | null): string {
  return value ?? "—";
}

function formatLatency(value: number | null): string {
  return value === null ? "—" : `${value} ms`;
}

function isManual(ch: Channel): boolean {
  return ch.name_zh_manual !== null || ch.translation_source === "manual";
}

function countryName(code: string): string {
  const country = countries.value.find((c) => c.code === code);
  return country?.name_zh || country?.name_en || code;
}

function buildQuery(): string {
  const params = new URLSearchParams();
  if (filterCountry.value && !filterGroup.value) {
    params.set("country", filterCountry.value);
  }
  if (filterGroup.value) params.set("group", filterGroup.value);
  if (filterStatus.value) params.set("status", filterStatus.value);
  const needle = filterQ.value.trim();
  if (needle) params.set("q", needle);
  if (filterGeo.value === "true" || filterGeo.value === "false") {
    params.set("geo_blocked", filterGeo.value);
  }
  const query = params.toString();
  return query ? `?${query}` : "";
}

async function loadCountries() {
  try {
    countries.value = await api<Country[]>("/api/countries");
  } catch (e) {
    error.value = errorText(e, "加载国家列表失败");
  }
}

async function loadGroups() {
  try {
    groups.value = await api<ChannelGroup[]>("/api/channel-groups");
  } catch (e) {
    error.value = errorText(e, "加载分组列表失败");
  }
}

async function loadChannels() {
  loading.value = true;
  error.value = "";
  try {
    const list = await api<Channel[]>(`/api/channels${buildQuery()}`);
    channels.value = list;
    for (const ch of list) {
      drafts[ch.id] = ch.name_zh_manual ?? ch.name_zh ?? "";
      applySame[ch.id] = applySame[ch.id] ?? false;
    }
  } catch (e) {
    error.value = errorText(e, "加载频道列表失败");
  } finally {
    loading.value = false;
  }
}

async function mutate(action: () => Promise<unknown>, okMessage: string) {
  busy.value = true;
  error.value = "";
  message.value = "";
  try {
    await action();
    await loadChannels();
    if (!error.value) message.value = okMessage;
  } catch (e) {
    error.value = errorText(e, "操作失败");
  } finally {
    busy.value = false;
  }
}

function saveTranslation(ch: Channel) {
  return mutate(
    () =>
      api<Channel>(`/api/channels/${ch.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name_zh: drafts[ch.id] ?? "",
          apply_to_same_name: applySame[ch.id] ?? false,
        }),
      }),
    "已保存译文",
  );
}

function clearTranslation(ch: Channel) {
  return mutate(
    () =>
      api<Channel>(`/api/channels/${ch.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          name_zh: "",
          apply_to_same_name: applySame[ch.id] ?? false,
        }),
      }),
    "已清空译文",
  );
}

function toggleChannel(ch: Channel) {
  return mutate(
    () =>
      api<Channel>(`/api/channels/${ch.id}`, {
        method: "PATCH",
        body: JSON.stringify({ disabled: !ch.disabled }),
      }),
    ch.disabled ? "已启用频道" : "已禁用频道",
  );
}

function probeStream(s: Stream) {
  return mutate(
    () => api<Stream>(`/api/streams/${s.id}/probe`, { method: "POST" }),
    "探测完成",
  );
}

function toggleStream(s: Stream) {
  return mutate(
    () =>
      api<Stream>(`/api/streams/${s.id}`, {
        method: "PATCH",
        body: JSON.stringify({ disabled: !s.disabled }),
      }),
    s.disabled ? "已启用流" : "已禁用流",
  );
}

function toggleExpanded(id: number) {
  if (expanded.value.includes(id)) {
    expanded.value = expanded.value.filter((x) => x !== id);
  } else {
    expanded.value = [...expanded.value, id];
  }
}

onMounted(async () => {
  await Promise.all([loadCountries(), loadGroups(), loadChannels()]);
});
</script>

<template>
  <section class="channels">
    <h1>频道</h1>

    <form class="filters" @submit.prevent="loadChannels">
      <select
        v-model="filterCountry"
        aria-label="国家"
        :disabled="!!filterGroup"
      >
        <option value="">全部国家</option>
        <option v-for="c in countries" :key="c.code" :value="c.code">
          {{ c.name_zh || c.name_en }} ({{ c.code }})
        </option>
      </select>
      <select
        v-model="filterGroup"
        aria-label="M3U 分组"
        :disabled="!!filterCountry"
      >
        <option value="">全部 M3U 分组</option>
        <option v-for="g in groups" :key="g.title" :value="g.title">
          {{ g.title }} ({{ g.channel_count }})
        </option>
      </select>
      <select v-model="filterStatus" aria-label="状态">
        <option value="">全部状态</option>
        <option value="ok">可用</option>
        <option value="failed">失败</option>
        <option value="unknown">未知</option>
        <option value="disabled">已禁用</option>
      </select>
      <input v-model="filterQ" type="search" placeholder="搜索频道名" />
      <select v-model="filterGeo" aria-label="geo-blocked">
        <option value="">全部 geo</option>
        <option value="true">仅 geo-blocked</option>
        <option value="false">排除 geo-blocked</option>
      </select>
      <button type="submit" :disabled="loading">查询</button>
    </form>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="message" class="message">{{ message }}</p>

    <table>
      <thead>
        <tr>
          <th>英文名</th>
          <th>译文</th>
          <th>分组</th>
          <th>状态</th>
          <th>操作</th>
        </tr>
      </thead>
      <tbody>
        <template v-for="ch in channels" :key="ch.id">
          <tr>
            <td>
              {{ ch.name_en }}
              <span v-if="ch.is_geo_blocked" class="tag">geo</span>
            </td>
            <td>
              <div class="translation">
                <input
                  v-model="drafts[ch.id]"
                  type="text"
                  placeholder="译文"
                  class="zh-input"
                />
                <label class="inline">
                  <input v-model="applySame[ch.id]" type="checkbox" />
                  应用到同名频道
                </label>
                <button
                  type="button"
                  :disabled="busy"
                  @click="saveTranslation(ch)"
                >
                  保存
                </button>
                <button
                  type="button"
                  :disabled="busy"
                  @click="clearTranslation(ch)"
                >
                  清空
                </button>
                <span class="current">
                  当前：{{ ch.name_zh || "—" }}
                  <span v-if="isManual(ch)" class="tag">手动</span>
                </span>
              </div>
            </td>
            <td>
              {{
                ch.source === "m3u"
                  ? ch.group_title || "其它"
                  : countryName(ch.country)
              }}
            </td>
            <td :class="`status-${ch.status}`">
              {{ channelStatusLabels[ch.status] ?? ch.status }}
            </td>
            <td class="actions">
              <button
                type="button"
                :disabled="busy"
                @click="toggleChannel(ch)"
              >
                {{ ch.disabled ? "启用" : "禁用" }}
              </button>
              <button
                type="button"
                :disabled="busy"
                @click="toggleExpanded(ch.id)"
              >
                {{ expanded.includes(ch.id) ? "收起" : "展开" }}
              </button>
            </td>
          </tr>
          <tr v-if="expanded.includes(ch.id)" class="streams-row">
            <td colspan="5">
              <table class="streams">
                <thead>
                  <tr>
                    <th>URL</th>
                    <th>状态</th>
                    <th>耗时</th>
                    <th>连续失败</th>
                    <th>最后检查</th>
                    <th>最后错误</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="s in ch.streams" :key="s.id">
                    <td class="url">{{ s.url }}</td>
                    <td :class="`status-${s.disabled ? 'disabled' : s.status}`">
                      {{ s.disabled ? "已禁用" : streamStatusLabels[s.status] }}
                    </td>
                    <td>{{ formatLatency(s.latency_ms) }}</td>
                    <td>{{ s.consecutive_failures }}</td>
                    <td>{{ formatTime(s.last_checked_at) }}</td>
                    <td class="last-error">{{ s.last_error || "—" }}</td>
                    <td class="actions">
                      <button
                        type="button"
                        :disabled="busy"
                        @click="probeStream(s)"
                      >
                        立即探测
                      </button>
                      <button
                        type="button"
                        :disabled="busy"
                        @click="toggleStream(s)"
                      >
                        {{ s.disabled ? "启用" : "禁用" }}
                      </button>
                    </td>
                  </tr>
                  <tr v-if="ch.streams.length === 0">
                    <td colspan="7" class="empty">暂无流</td>
                  </tr>
                </tbody>
              </table>
            </td>
          </tr>
        </template>
        <tr v-if="!loading && channels.length === 0">
          <td colspan="5" class="empty">暂无数据</td>
        </tr>
      </tbody>
    </table>
  </section>
</template>

<style scoped>
h1 {
  margin: 0 0 12px;
  font-size: 20px;
}

.filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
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
  white-space: nowrap;
}

.translation {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.zh-input {
  width: 160px;
}

.inline {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.current {
  color: #666;
  font-size: 12px;
}

.actions {
  white-space: nowrap;
}

.actions button + button {
  margin-left: 4px;
}

.streams-row {
  background: #fafafa;
}

.streams {
  width: 100%;
}

.streams th,
.streams td {
  border-bottom: 1px solid #eee;
  font-size: 13px;
}

.url {
  word-break: break-all;
  max-width: 320px;
}

.last-error {
  word-break: break-all;
  max-width: 240px;
  color: #c00;
}

.tag {
  display: inline-block;
  padding: 0 4px;
  border-radius: 3px;
  background: #eee;
  color: #555;
  font-size: 11px;
}

.status-ok {
  color: #070;
}

.status-failed {
  color: #c00;
}

.status-disabled {
  color: #888;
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
