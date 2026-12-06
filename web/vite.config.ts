/// <reference types="vitest/config" />
import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

// Keep the entry stylesheet (workbench.css + foundation.css) first in <head> so split chunk CSS
// preserves the exact cascade order of the unsplit build.
function entryCssFirst(): Plugin {
  return {
    name: "entry-css-first",
    transformIndexHtml: {
      order: "post",
      handler(html) {
        const sheets = html.match(/[ \t]*<link rel="stylesheet"[^>]*>\r?\n?/g);
        if (!sheets || sheets.length < 2) return html;
        const entryIndex = sheets.findIndex((tag) => /href="\/assets\/index-[^"]+\.css"/.test(tag));
        if (entryIndex <= 0) return html;
        const reordered = [sheets[entryIndex]!, ...sheets.filter((_, idx) => idx !== entryIndex)];
        let cursor = 0;
        return html.replace(/[ \t]*<link rel="stylesheet"[^>]*>\r?\n?/g, () => reordered[cursor++]!);
      },
    },
  };
}

// The built interface ships inside the Python package and is served by the local workbench.
export default defineConfig({
  base: "/",
  plugins: [react(), entryCssFirst()],
  build: {
    outDir: "../research_multiplier/workbench/app",
    emptyOutDir: true,
    // The server's content security policy allows only same-origin files:
    // no inline scripts, no data: URLs.
    assetsInlineLimit: 0,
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
