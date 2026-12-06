import { defineConfig, devices } from "@playwright/test";

// End-to-end parity tests for the React workbench (roadmap P1.4) against the synthetic
// fixture server in tests/fixtures. Set PW_CHANNEL=chrome to use an installed Chrome locally.
const baseURL = process.env.PW_FIXTURE_ORIGIN;
if (!baseURL) throw new Error("Run Playwright through pnpm e2e so each run owns its fixture server.");
const visual = process.env.PW_VISUAL === "1";
const visualSpec = "**/visual-baselines.spec.ts";

export default defineConfig({
  testDir: "e2e",
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["github"]] : "list",
  use: {
    baseURL,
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
});
