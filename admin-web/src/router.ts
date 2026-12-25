import { defineComponent, h } from "vue";
import {
  createRouter,
  createWebHashHistory,
  type RouteRecordRaw,
} from "vue-router";

import LoginView from "./views/LoginView.vue";

function placeholder(label: string) {
  return defineComponent({
    name: "PlaceholderView",
    render: () => h("p", { class: "placeholder" }, `${label}（待实现）`),
  });
}

const routes: RouteRecordRaw[] = [
  { path: "/", redirect: "/countries" },
  { path: "/login", name: "login", component: LoginView },
  { path: "/countries", name: "countries", component: placeholder("地区页") },
  { path: "/channels", name: "channels", component: placeholder("频道页") },
  { path: "/status", name: "status", component: placeholder("状态页") },
  { path: "/settings", name: "settings", component: placeholder("设置页") },
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
});

export default router;
