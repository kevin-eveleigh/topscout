import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Dev: the API runs on :8000 (`uv run topscout api --port 8000`) with
// TOPSCOUT_COOKIE_SECURE=false; Vite proxies it so the app stays same-origin.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/telegram": "http://127.0.0.1:8000",
    },
  },
  build: { outDir: "dist", sourcemap: true },
  test: { environment: "jsdom" },
});
