<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";

import { api, ApiError } from "../api";
import type { Settings } from "../types";

type NumericKey =
  | "refresh_interval_hours"
  | "probe_concurrency"
  | "probe_timeout_seconds"
  | "probe_ttl_hours"
  | "failure_threshold";

interface NumericField {
  key: NumericKey;
  label: string;
  step: string;
  integer: boolean;
}

const numericFields: NumericField[] = [
  {
    key: "refresh_interval_hours",
    label: "刷新间隔（小时）",
    step: "any",
    integer: false,
  },
  { key: "probe_concurrency", label: "探测并发数", step: "1", integer: true },
  {
    key: "probe_timeout_seconds",
    label: "探测超时（秒）",
    step: "any",
    integer: false,
  },
  {
    key: "probe_ttl_hours",
    label: "探测有效期（小时）",
    step: "any",
    integer: false,
  },
  { key: "failure_threshold", label: "失败阈值", step: "1", integer: true },
];

interface SettingsForm {
  refresh_interval_hours: number | string;
  probe_concurrency: number | string;
  probe_timeout_seconds: number | string;
  probe_ttl_hours: number | string;
  failure_threshold: number | string;
  exclude_geo_blocked: boolean;
  output_all_streams: boolean;
  user_agent: string;
}

const form = reactive<SettingsForm>({
  refresh_interval_hours: 0,
  probe_concurrency: 0,
  probe_timeout_seconds: 0,
  probe_ttl_hours: 0,
  failure_threshold: 0,
  exclude_geo_blocked: false,
  output_all_streams: false,
  user_agent: "",
});
const llmConfigured = ref(false);
const loading = ref(false);
const saving = ref(false);
const error = ref("");
const message = ref("");

function errorText(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

function applySettings(s: Settings) {
  form.refresh_interval_hours = s.refresh_interval_hours;
  form.probe_concurrency = s.probe_concurrency;
  form.probe_timeout_seconds = s.probe_timeout_seconds;
  form.probe_ttl_hours = s.probe_ttl_hours;
  form.failure_threshold = s.failure_threshold;
  form.exclude_geo_blocked = s.exclude_geo_blocked;
  form.output_all_streams = s.output_all_streams;
  form.user_agent = s.user_agent;
  llmConfigured.value = s.llm_configured;
}

async function load() {
  loading.value = true;
  error.value = "";
  try {
    applySettings(await api<Settings>("/api/settings"));
  } catch (e) {
    error.value = errorText(e, "加载设置失败");
  } finally {
    loading.value = false;
  }
}

function parseNumeric(field: NumericField): number | null {
  const raw = form[field.key];
  if (raw === "" || typeof raw !== "number" || !Number.isFinite(raw)) {
    return null;
  }
  if (field.integer && !Number.isInteger(raw)) return null;
  return raw;
}

async function save() {
  error.value = "";
  message.value = "";
  const numbers: Partial<Record<NumericKey, number>> = {};
  for (const field of numericFields) {
    const value = parseNumeric(field);
    if (value === null) {
      error.value = `${field.label}必须是${field.integer ? "整数" : "数字"}`;
      return;
    }
    numbers[field.key] = value;
  }
  if (!form.user_agent.trim()) {
    error.value = "User-Agent 不能为空";
    return;
  }

  saving.value = true;
  try {
    const body = {
      ...numbers,
      exclude_geo_blocked: form.exclude_geo_blocked,
      output_all_streams: form.output_all_streams,
      user_agent: form.user_agent,
    };
    applySettings(
      await api<Settings>("/api/settings", {
        method: "PUT",
        body: JSON.stringify(body),
      }),
    );
    message.value = "已保存";
  } catch (e) {
    error.value = errorText(e, "保存失败");
  } finally {
    saving.value = false;
  }
}

onMounted(load);
</script>

<template>
  <section class="settings">
    <h1>设置</h1>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="message" class="message">{{ message }}</p>

    <form class="form" @submit.prevent="save">
      <label v-for="field in numericFields" :key="field.key" class="row">
        <span class="label">{{ field.label }}</span>
        <input
          v-model.number="form[field.key]"
          type="number"
          :step="field.step"
        />
      </label>

      <label class="row">
        <span class="label">排除 geo-blocked 频道</span>
        <input v-model="form.exclude_geo_blocked" type="checkbox" />
      </label>

      <label class="row">
        <span class="label">输出全部流</span>
        <input v-model="form.output_all_streams" type="checkbox" />
      </label>

      <label class="row">
        <span class="label">User-Agent</span>
        <input v-model="form.user_agent" type="text" class="user-agent" />
      </label>

      <p class="row">
        <span class="label">LLM 配置</span>
        <span :class="llmConfigured ? 'llm-ok' : 'llm-off'">
          {{ llmConfigured ? "已配置" : "未配置" }}
        </span>
      </p>

      <div class="actions">
        <button type="submit" :disabled="loading || saving">
          {{ saving ? "保存中…" : "保存" }}
        </button>
      </div>
    </form>
  </section>
</template>

<style scoped>
h1 {
  margin: 0 0 12px;
  font-size: 20px;
}

.form {
  max-width: 520px;
}

.row {
  display: grid;
  grid-template-columns: 200px 1fr;
  align-items: center;
  gap: 12px;
  margin-bottom: 10px;
}

.label {
  color: #333;
}

input[type="number"],
input[type="text"] {
  width: 100%;
  box-sizing: border-box;
}

.actions {
  margin-top: 16px;
  padding-left: 212px;
}

.llm-ok {
  color: #070;
}

.llm-off {
  color: #c00;
}

.error {
  color: #c00;
}

.message {
  color: #070;
}
</style>
