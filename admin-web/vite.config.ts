import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [vue()],
  server: {
    proxy: {
      "/api": "http://localhost:8080",
      "/playlist.m3u": "http://localhost:8080",
    },
  },
  build: { outDir: "dist" },
});
