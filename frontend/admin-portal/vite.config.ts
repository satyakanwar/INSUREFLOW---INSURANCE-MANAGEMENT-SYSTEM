/// <reference types="vitest/config" />
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

// All API calls go to /api/v1 on the same origin. In development Vite proxies them to the API Gateway,
// so the browser never talks to individual services and no CORS is needed. In production Nginx does the same.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const gateway = env.VITE_GATEWAY_URL || "http://localhost:8000";
  return {
    plugins: [react(), tailwindcss()],
    server: { port: 5174, strictPort: true, proxy: { "/api": { target: gateway, changeOrigin: true } } },
    preview: { port: 4174, proxy: { "/api": { target: gateway, changeOrigin: true } } },
    build: { sourcemap: false, outDir: "dist" },
    test: { environment: "jsdom", setupFiles: ["./src/test/setup.ts"], css: false },
  };
});
