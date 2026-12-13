// SPDX-License-Identifier: Apache-2.0
import { expect, test, type Page } from "@playwright/test";
import { FIXTURE_CLAIM_TITLE } from "./project-map";
import { railSpace } from "./navigation";
import { layoutViolations } from "./layout-invariants";

const panel = (page: Page) => page.locator(".work-waiting");
const rows = (page: Page) => panel(page).locator(".waiting-row");
const empty = "Nothing is waiting for you.";
const retry = (page: Page) => panel(page).getByRole("button", { name: "Retry loading" });

async function open(page: Page) {
  await page.goto("/#session=fixture");
  await railSpace(page, "Work").click();
  await expect(panel(page)).toBeVisible();
}

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

for (const [path, reason, count] of [
  ["inbox", "Could not load reviews and questions.", 0],
  ["team", "Could not load jobs.", 2],
  ["agent-work", "Could not load Agent tasks.", 2],
] as const) {
  test("a failed " + path + " read never reports an empty queue and retries in place", async ({ page }) => {
    let failed = true;
    await page.route("**/api/" + path, (route) =>
      failed ? route.fulfill({ status: 503, json: { error: "unavailable" } }) : route.continue(),
    );
    await open(page);
    await expect(panel(page)).toContainText(reason);
    await expect(panel(page)).not.toContainText(empty);
    await expect(panel(page)).not.toContainText("Needs you · 0");
    await expect(rows(page)).toHaveCount(count);
    if (count) {
      await rows(page).first().locator(".waiting-main").press("Enter");
      await expect(page.locator(".work-peek")).toContainText("reverseZeroAdd");
      await page.keyboard.press("Escape");
      await expect(rows(page).first().locator(".waiting-main")).toBeFocused();
    }
    failed = false;
    await retry(page).press("Enter");
    await expect(retry(page)).toHaveCount(0);
    await expect(rows(page)).toHaveCount(2);
    await expect(panel(page)).toContainText("Needs you · 2");
    await expect(railSpace(page, "Work")).toHaveAccessibleName("Work · 2 waiting for you");
  });
}

test("a pending read cannot look empty and a chat error does not block a confirmed empty list", async ({ page }) => {
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/conversations", (route) => route.fulfill({ status: 503, json: { error: "unavailable" } }));
  await page.route("**/api/inbox", async (route) => {
    await gate;
    await route.fulfill({ json: { items: [] } });
  });
  try {
    await open(page);
    await expect(panel(page)).toContainText("Checking for work…");
    await expect(panel(page)).not.toContainText(empty);
  } finally {
    release();
  }
  await expect(panel(page)).toContainText(empty);
  await expect(retry(page)).toHaveCount(0);
});

test("identity and project upgrade failures give specific recovery instructions", async ({ page }) => {
  await page.route("**/api/inbox", (route) =>
    route.fulfill({ status: 403, json: { error: { code: "review.identity_required" } } }),
  );
  await page.route("**/api/agent-work", (route) => route.fulfill({ json: { available: false, tasks: [] } }));
  await open(page);
  await expect(panel(page)).toContainText("local researcher");
  await expect(panel(page)).toContainText("upgrade");
  await expect(panel(page)).not.toContainText(empty);
});

test("an older project without a bound identity points to the same recovery", async ({ page }) => {
  await page.route("**/api/inbox", (route) =>
    route.fulfill({ status: 403, json: { error: "Bind the workspace to its database to resolve a local user." } }),
  );
  await open(page);
  await expect(panel(page)).toContainText("local researcher");
  await expect(panel(page)).toContainText("Reopen it with your identity in the Trellin app");
  await expect(panel(page)).not.toContainText(empty);
});

for (const chinese of [false, true]) {
  for (const width of [640, 1440]) {
    test(
      "waiting rows show the claim, declaration and elapsed time at " + width + (chinese ? " Chinese" : " English"),
      async ({ page }, info) => {
        await page.setViewportSize({ width, height: width === 640 ? 460 : 900 });
        if (chinese) await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
        await page.clock.setFixedTime(new Date("2026-11-25T10:00:00Z"));
        await page.route("**/api/inbox", async (route) => {
          const response = await route.fetch();
          const inbox = await response.json();
          inbox.items[0].waiting_since = "2026-11-25T07:00:00Z";
          inbox.items[1].waiting_since = "2026-11-25T06:00:00Z";
          await route.fulfill({ response, json: inbox });
        });
        await page.goto("/#session=fixture");
        await railSpace(page, chinese ? "工作" : "Work").click();
        const first = rows(page).first();
        await expect(first.locator("strong")).toHaveText(FIXTURE_CLAIM_TITLE);
        await expect(first.locator("small")).toHaveText("reverseZeroAdd");
        expect(await first.locator("small").evaluate((cell) => cell.scrollWidth <= cell.clientWidth)).toBe(true);
        await expect(first.locator("time")).toHaveText(chinese ? /3\s*小时前/ : /3 hours ago/);
        await expect(first.locator("time")).toHaveAttribute("title", /2026/);
        await expect(rows(page).nth(1).locator("strong")).toHaveText("单射映射的复合");
        await page.waitForLoadState("networkidle");
        for (const colorScheme of ["light", "dark"] as const) {
          await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
          expect(await layoutViolations(page)).toEqual([]);
          await page.screenshot({
            path: info.outputPath("waiting-" + width + "-" + (chinese ? "zh" : "en") + "-" + colorScheme + ".png"),
          });
        }
      },
    );
  }
}
