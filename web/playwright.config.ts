import { defineConfig, devices } from "@playwright/test";

// End-to-end parity tests for the React workbench (roadmap P1.4) against the synthetic
// fixture server in tests/fixtures. Set PW_CHANNEL=chrome to use an installed Chrome locally.
const PORT = 4174;
const visual = process.env.PW_VISUAL === "1";
const visualSpec = "**/visual-baselines.spec.ts";

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    channel: process.env.PW_CHANNEL,
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure",
  },
  projects: visual
    ? [
        {
          name: "visual",
          testMatch: visualSpec,
          retries: 0,
          use: {
            browserName: "chromium",
            channel: undefined,
            deviceScaleFactor: 1,
            locale: "en-US",
            timezoneId: "UTC",
            contextOptions: { reducedMotion: "reduce" },
            trace: "off",
          },
          expect: { toHaveScreenshot: { animations: "disabled", caret: "hide", scale: "css", maxDiffPixels: 0 } },
        },
      ]
    : [
        {
          name: "chromium",
          testIgnore: visualSpec,
          use: { ...devices["Desktop Chrome"], viewport: { width: 1440, height: 900 } },
        },
      ],
  webServer: {
    command: process.env.CI
      ? `python3 ../tests/fixtures/workbench_fixture.py --port ${PORT}`
      : `node ./node_modules/vite/bin/vite.js build && python3 ../tests/fixtures/workbench_fixture.py --port ${PORT}`,
    url: `http://127.0.0.1:${PORT}/`,
    env: visual ? { WORKBENCH_FIXTURE_TIME: "2026-11-20T12:00:00+00:00" } : undefined,
    reuseExistingServer: !process.env.CI && !visual,
    timeout: 30_000,
  },
});
