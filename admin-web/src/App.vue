<script setup lang="ts">
import { computed } from "vue";
import { useRoute, useRouter } from "vue-router";

import { api } from "./api";

const route = useRoute();
const router = useRouter();

const isLogin = computed(() => route.path === "/login");

const links = [
  { to: "/countries", label: "地区" },
  { to: "/channels", label: "频道" },
  { to: "/status", label: "状态" },
  { to: "/settings", label: "设置" },
];

async function logout() {
  try {
    await api("/api/auth/logout", { method: "POST" });
  } catch {
    // Navigation to the login page still proceeds.
  }
  await router.push("/login");
}
</script>

<template>
  <nav v-if="!isLogin" class="nav">
    <router-link v-for="link in links" :key="link.to" :to="link.to">
      {{ link.label }}
    </router-link>
    <button type="button" class="logout" @click="logout">退出</button>
  </nav>
  <router-view />
</template>

<style>
body {
  margin: 0;
}

#app {
  max-width: 1200px;
  margin: 0 auto;
  padding: 16px;
  font-family: system-ui, -apple-system, "PingFang SC", "Microsoft YaHei",
    sans-serif;
  color: #222;
}

.nav {
  display: flex;
  align-items: center;
  gap: 16px;
  padding-bottom: 8px;
  margin-bottom: 16px;
  border-bottom: 1px solid #ddd;
}

.nav a {
  color: #222;
  text-decoration: none;
}

.nav a.router-link-active {
  font-weight: 600;
  text-decoration: underline;
}

.nav .logout {
  margin-left: auto;
}
</style>
