import {
  createRouter,
  createWebHashHistory,
  type RouteRecordRaw,
} from "vue-router";

import ChannelsView from "./views/ChannelsView.vue";
import CountriesView from "./views/CountriesView.vue";
import LoginView from "./views/LoginView.vue";
import SettingsView from "./views/SettingsView.vue";
import StatusView from "./views/StatusView.vue";

const routes: RouteRecordRaw[] = [
  { path: "/", redirect: "/countries" },
  { path: "/login", name: "login", component: LoginView },
  { path: "/countries", name: "countries", component: CountriesView },
  { path: "/channels", name: "channels", component: ChannelsView },
  { path: "/status", name: "status", component: StatusView },
  { path: "/settings", name: "settings", component: SettingsView },
];

export const router = createRouter({
  history: createWebHashHistory(),
  routes,
});

export default router;
