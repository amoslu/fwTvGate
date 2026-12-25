<script setup lang="ts">
import { computed, onMounted, ref } from "vue";

import { api, ApiError } from "../api";
import type { Country, FetchStatus } from "../types";

const countries = ref<Country[]>([]);
const search = ref("");
const loading = ref(false);
const saving = ref(false);
const error = ref("");
const message = ref("");

const filtered = computed(() => {
  const needle = search.value.trim().toLowerCase();
  if (!needle) return countries.value;
  return countries.value.filter(
    (c) =>
      c.name_zh.toLowerCase().includes(needle) ||
      c.name_en.toLowerCase().includes(needle),
  );
});

const fetchStatusLabels: Record<FetchStatus, string> = {
  never: "未拉取",
  ok: "成功",
  error: "失败",
};

function formatTime(value: string | null): string {
  return value ?? "—";
}

function errorText(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

async function load() {
  loading.value = true;
  error.value = "";
  try {
    countries.value = await api<Country[]>("/api/countries");
  } catch (e) {
    error.value = errorText(e, "加载国家列表失败");
  } finally {
    loading.value = false;
  }
}

async function save() {
  saving.value = true;
  error.value = "";
  message.value = "";
  try {
    const enabled = countries.value
      .filter((c) => c.enabled)
      .map((c) => c.code);
    await api<Country[]>("/api/countries", {
      method: "PUT",
      body: JSON.stringify({ enabled }),
    });
    await load();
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
  <section class="countries">
    <div class="toolbar">
      <h1>地区</h1>
      <input
        v-model="search"
        type="search"
        placeholder="按中英文名搜索"
        class="search"
      />
      <button type="button" :disabled="saving || loading" @click="save">
        {{ saving ? "保存中…" : "保存" }}
      </button>
    </div>

    <p v-if="error" class="error">{{ error }}</p>
    <p v-if="message" class="message">{{ message }}</p>

    <table>
      <thead>
        <tr>
          <th>启用</th>
          <th>中文名</th>
          <th>英文名</th>
          <th>频道数</th>
          <th>最后拉取时间</th>
          <th>拉取状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="c in filtered" :key="c.code">
          <td><input v-model="c.enabled" type="checkbox" /></td>
          <td>{{ c.name_zh || "—" }}</td>
          <td>{{ c.name_en }}</td>
          <td>{{ c.channel_count }}</td>
          <td>{{ formatTime(c.last_fetched_at) }}</td>
          <td>{{ fetchStatusLabels[c.fetch_status] ?? c.fetch_status }}</td>
        </tr>
        <tr v-if="!loading && filtered.length === 0">
          <td colspan="6" class="empty">暂无数据</td>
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

.search {
  width: 240px;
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
}

th {
  background: #f7f7f7;
  font-weight: 600;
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
