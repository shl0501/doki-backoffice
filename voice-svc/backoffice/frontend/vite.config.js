import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// env 파일을 읽을 디렉터리 — 이 설정 파일이 있는 곳(= vite root)이다.
const HERE = dirname(fileURLToPath(import.meta.url));

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, HERE, "");
  const target = env.VITE_DEV_PROXY_TARGET || "http://localhost:8788";
  return {
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/api": { target, changeOrigin: true, ws: true },
      },
    },
    build: { outDir: "dist", sourcemap: true },
  };
});
