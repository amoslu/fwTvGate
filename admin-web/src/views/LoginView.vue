<script setup lang="ts">
import { ref } from "vue";
import { useRouter } from "vue-router";

import { api } from "../api";

const router = useRouter();

const password = ref("");
const error = ref("");
const loading = ref(false);

async function submit() {
  error.value = "";
  loading.value = true;
  try {
    await api<{ ok: boolean }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password: password.value }),
    });
    await router.push("/countries");
  } catch {
    error.value = "密码错误";
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <form class="login" @submit.prevent="submit">
    <h1>fwTvGate 管理后台</h1>
    <label>
      密码
      <input
        v-model="password"
        type="password"
        autocomplete="current-password"
        autofocus
      />
    </label>
    <button type="submit" :disabled="loading">登录</button>
    <p v-if="error" class="error">{{ error }}</p>
  </form>
</template>

<style scoped>
.login {
  display: flex;
  flex-direction: column;
  gap: 12px;
  max-width: 320px;
  margin: 64px auto 0;
}

.login label {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.error {
  color: #c00;
  margin: 0;
}
</style>
