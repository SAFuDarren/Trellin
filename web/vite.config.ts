/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The built interface ships inside the Python package and is served by the local workbench.
export default defineConfig({
  base: "/",
  plugins: [react()],
  build: {
    outDir: "../research_multiplier/workbench/app",
    emptyOutDir: true,
    // The server's content security policy allows only same-origin files:
    // no inline scripts, no data: URLs.
    assetsInlineLimit: 0,
    // Keep one stylesheet so split JS chunks never alter CSS cascade order.
    cssCodeSplit: false,
    modulePreload: { polyfill: false },
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("/node_modules/")) return "vendor";
          return undefined;
        },
      },
    },
  },
  server: {
    proxy: {
      "/api": { target: process.env.RM_WORKBENCH_URL ?? "http://127.0.0.1:8765", changeOrigin: false },
    },
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["./src/i18n/testSetup.ts"],
    globals: true,
  },
});
