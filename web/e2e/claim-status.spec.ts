// SPDX-License-Identifier: Apache-2.0
import { expect, test, type Locator } from "@playwright/test";
import { railSpace } from "./navigation";
import { mapClaim } from "./project-map";

// This open claim has an unanswered clarification. Both facts must survive a change of layout.
const title = "单射映射的复合";

async function appearance(icon: Locator) {
  await expect(icon).toBeVisible();
  await expect(icon).toHaveAttribute("data-glyph", /.+/);
  await expect(icon).toHaveAttribute("data-tone", /.+/);
  return icon.evaluate((node) => ({
    glyph: node.getAttribute("data-glyph"),
    tone: node.getAttribute("data-tone"),
    stroke: getComputedStyle(node).stroke,
  }));
}

for (const [lang, work, display, board, list, table, open, decision] of [
  ["en", "Work", "Display", "Status board", "List", "Table", "In progress", "Needs a decision"],
  ["zh-CN", "工作", "显示", "状态看板", "列表", "表格", "进行中", "需要决定"],
] as const) {
  test(`the same claim keeps its status and separate decision across all layouts in ${lang}`, async ({
    page,
    request,
  }) => {
    await request.post("/__reset", { data: {} });
    await page.addInitScript((language) => localStorage.setItem("research-multiplier-language", language), lang);
    await page.goto("/#session=fixture");

    async function marks(card: Locator) {
      await expect(card).toContainText(decision);
      const primary = await appearance(card.locator('svg[data-status-kind="claim"][data-status="open"]'));
      const pending = await appearance(card.locator('svg[data-status-kind="progress"][data-status="decision"]'));
      expect(primary.glyph).not.toBe(pending.glyph);
      return { primary, pending };
    }

    const expected = await marks(mapClaim(page, title));
    const proved = mapClaim(page, "连续自然数之积的奇偶性");
    await expect(proved.locator('svg[data-status-kind="claim"][data-status="proved"]')).toBeVisible();
    await expect(proved.getByText("Lean", { exact: true })).toBeVisible();
    await railSpace(page, work).click();
    const lanes = page.getByRole("group", { name: new RegExp(open + "$") });
    expect(await marks(lanes.locator(".lane-card").filter({ hasText: title }))).toEqual(expected);

    const trigger = page.getByRole("button", { name: display, exact: true });
    const row = page.getByRole("row", { name: new RegExp(title) });
    for (const [mode, cards] of [
      [board, page.getByRole("region", { name: open, exact: true }).locator("article")],
      [list, page.locator(".work-display-list > li")],
      [table, row],
    ] as const) {
      await trigger.click();
      await page.getByRole("menuitemradio", { name: mode, exact: true }).press("Enter");
      await expect(trigger).toBeFocused();
      expect(await marks(cards.filter({ hasText: title }))).toEqual(expected);
    }

    const preview = row.getByRole("button", { name: title, exact: true });
    await preview.press("Enter");
    await expect(page.locator(".claim-reader")).toBeVisible();
    await expect(page.locator("#claim-reader-title")).toHaveText(title);
  });
}

// The same probe can be copied onto a base revision. Timing is evidence, never a CI threshold.
test("profile the first usable map and Work layout", async ({ page, request }) => {
  await request.post("/__reset", { data: {} });
  const calls: string[] = [];
  page.on("request", (req) => {
    const path = new URL(req.url()).pathname;
    if (path.startsWith("/api/")) calls.push(req.method() + " " + path);
  });
  const started = performance.now();
  await page.goto("/#session=fixture");
  await mapClaim(page, title).waitFor();
  const mapMs = Math.round(performance.now() - started);
  await page.waitForLoadState("networkidle");
  const workStart = performance.now();
  await railSpace(page, "Work").click();
  await page.locator(".lane-card-toggle").filter({ hasText: title }).waitFor();
  const workMs = Math.round(performance.now() - workStart);
  await expect(page.locator(".lane-card-toggle, .lane-row-toggle")).toHaveCount(5);
  expect(calls.filter((call) => call.startsWith("POST "))).toEqual([]);
  if (process.env.PW_STATUS_PROFILE)
    console.log("Status profile", JSON.stringify({ mapMs, workMs, requests: calls.length }));
});
