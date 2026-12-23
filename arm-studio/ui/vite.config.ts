import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const backend = "http://127.0.0.1:8000";

export default defineConfig({
  base: "/studio/",
  plugins: [react()],
  build: { outDir: "../arm_studio/ui_dist", emptyOutDir: true, chunkSizeWarningLimit: 1200 },
  server: {
    // 開發時畫面走 Vite，其他全部轉給 armstudio。後端會檢查 Origin，所以要一起改寫。
    proxy: {
      "^/(?!studio/)": { target: backend, ws: true, changeOrigin: true, headers: { origin: backend } },
    },
  },
});
