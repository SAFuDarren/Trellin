// SPDX-License-Identifier: Apache-2.0
import { expect, test, type Page } from "@playwright/test";
import { clickInspectorAction, FIXTURE_CLAIM_TITLE, mapClaim, openAddEntry, openProof } from "./project-map";
import { layoutViolations } from "./layout-invariants";
import { workspace } from "./squad-run-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

const path = "/api/project-canvas/ideas";
const claim = "11111111-1111-4111-8111-111111111111";
const node = "obligation:55555555-5555-4555-8555-555555555555:2";

test.beforeEach(async ({ page, request }) => {
  await request.post("/__reset", { data: {} });
  await mockWorkspaceEvents(page, workspace);
});
test.afterEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

async function findIdea(page: Page, text: string, chinese = false) {
  await page.getByRole("button", { name: chinese ? "查找研究想法" : "Find research idea" }).press("Enter");
  const input = page.getByRole("combobox", { name: chinese ? "搜索研究想法" : "Search research ideas" });
  await input.fill(text);
  await expect(page.getByRole("option", { name: new RegExp(text) })).toBeVisible();
  await input.press("Enter");
}

test("capture a proof node, recover the same idea and return to its exact context without proof writes", async ({
  page,
  request,
}) => {
  const writes: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "POST") writes.push(new URL(req.url()).pathname);
  });
  await page.goto("/#session=fixture");
  await openProof(page);
  await page
    .locator(".main-proof-graph")
    .getByRole("button", { name: /^Proof obligation 2\b/ })
    .click();
  await openAddEntry(page, "New research idea…");
  const dialog = page.getByRole("dialog", { name: "New research idea", exact: true });
  await dialog.getByLabel("Idea title").fill("Check the reverse bound");
  await dialog.getByRole("button", { name: "Add idea to map" }).click();
  await expect(dialog).toBeHidden();
  const saved = (await (await request.get(path)).json()).ideas;
  expect(saved).toEqual([expect.objectContaining({ anchor_claim_id: claim, proof_node_id: node, revision: 1 })]);
  await page.locator(".proof-return").click();
  const card = page.locator('[data-idea-id="' + saved[0].id + '"]');
  await expect(card).toContainText("Unstarted");
  await expect(page.locator('[data-idea-link="true"]')).toHaveCount(1);
  await card.press("Enter");
  await page.getByRole("link", { name: "Open original proof node" }).press("Enter");
  await expect(page).toHaveURL(/node\/obligation%3A55555555-5555-4555-8555-555555555555%3A2/);
  await expect(page.locator(".proof-return")).toBeVisible();
  expect(writes.filter((item) => item.startsWith("/api/"))).toEqual([path]);
});

for (const chinese of [false, true]) {
  test(
    "personal idea visibility survives reopening without editing ideas " + (chinese ? "compact Chinese" : "English"),
    async ({ page, request }) => {
      await page.setViewportSize(chinese ? { width: 640, height: 460 } : { width: 1440, height: 900 });
      if (chinese) {
        await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
        await page.emulateMedia({ colorScheme: "dark" });
      }
      for (const title of ["First direction", "Second direction"]) {
        await request.post(path, { data: { action: "create", title } });
      }
      const before = (await (await request.get(path)).json()).ideas;
      const cards = page.locator(".project-canvas-idea-node");
      await page.goto("/#session=fixture");
      await expect(cards).toHaveCount(2);
      await findIdea(page, "First direction", chinese);
      const individual = page.getByRole("checkbox", {
        name: chinese ? "在地图上显示这条想法" : "Show this idea on the map",
      });
      await individual.press("Space");
      await expect(individual).not.toBeChecked();
      await page.keyboard.press("Escape");
      await expect(cards).toHaveCount(1);
      await expect(cards).toContainText("Second direction");
      const layer = page.getByRole("checkbox", { name: chinese ? "显示研究想法" : "Show research ideas" });
      await layer.press("Space");
      await expect(cards).toHaveCount(0);
      await page.reload();
      await expect(layer).not.toBeChecked();
      await expect(cards).toHaveCount(0);
      await layer.press("Space");
      await expect(cards).toHaveCount(1);
      await expect(cards).toContainText("Second direction");
      await findIdea(page, "First direction", chinese);
      await individual.press("Space");
      await expect(individual).toBeChecked();
      await page.keyboard.press("Escape");
      await expect(cards).toHaveCount(2);
      expect((await (await request.get(path)).json()).ideas).toEqual(before);
      await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeAttached();
    },
  );
}

test("a later result links back to its proof task without starting it", async ({ page, request }) => {
  await request.post(path, { data: { action: "create", title: "New result direction" } });
  const writes: string[] = [];
  page.on("request", (req) => {
    if (req.method() === "POST") writes.push(new URL(req.url()).pathname);
  });
  await page.goto("/#session=fixture");
  await findIdea(page, "New result direction");
  await page.getByRole("checkbox", { name: FIXTURE_CLAIM_TITLE }).check();
  await page.getByRole("button", { name: "Save idea" }).click();
  await expect(page.getByLabel("Idea title")).toBeHidden();
  await page.reload();
  await findIdea(page, "New result direction");
  await page.getByRole("link", { name: FIXTURE_CLAIM_TITLE }).press("Enter");
  await clickInspectorAction(page, "Proof task");
  await expect(page.getByRole("dialog", { name: "Proof task", exact: true })).toBeVisible();
  expect((await (await request.get(path)).json()).ideas[0].related_claim_ids).toEqual([claim]);
  expect(writes.filter((item) => item.startsWith("/api/"))).toEqual([path]);
});

test("a failed visibility change keeps the last saved layer and can be retried", async ({ page, request }) => {
  await request.post(path, { data: { action: "create", title: "Try another method" } });
  await page.goto("/#session=fixture");
  const layer = page.getByRole("checkbox", { name: "Show research ideas" });
  await expect(layer).toBeChecked();
  await page.route("**" + path, (route) => route.fulfill({ status: 503, json: { error: "unavailable" } }), {
    times: 1,
  });
  await layer.press("Space");
  await expect(page.getByText(/Could not update idea visibility/)).toBeVisible();
  await expect(layer).toBeChecked();
  await expect(page.locator(".project-canvas-idea-node")).toHaveCount(1);
  await layer.press("Space");
  await expect(layer).not.toBeChecked();
  await expect(page.locator(".project-canvas-idea-node")).toHaveCount(0);
  await expect(page.getByText(/Could not update idea visibility/)).toBeHidden();
});

test("a dense map wraps standalone ideas, reserves saved positions and keeps full titles searchable", async ({
  page,
  request,
}) => {
  await request.post(path, { data: { action: "create", title: "Manual position" } });
  const cards = page.locator(".project-canvas-idea-node");
  await page.goto("/#session=fixture");
  await expect(cards).toHaveCount(1);
  const point = await cards.evaluate((el: HTMLElement) => ({ x: el.offsetLeft, y: el.offsetTop }));
  const id = await cards.getAttribute("data-idea-id");
  await request.post(path, { data: { action: "move", id, ...point } });
  for (let i = 0; i < 16; i++) {
    await request.post(path, {
      data: {
        action: "create",
        title: "A long project idea ".repeat(5) + "direction " + i,
        note: "Example ".repeat(30),
      },
    });
  }
  await page.reload();
  await expect(cards).toHaveCount(17);
  const boxes = await cards.evaluateAll((elements) =>
    elements.map((item) => {
      const el = item as HTMLElement;
      return { x: el.offsetLeft, y: el.offsetTop, w: el.offsetWidth, h: el.offsetHeight, id: el.dataset.ideaId };
    }),
  );
  expect(boxes.find((box) => box.id === id)).toMatchObject(point);
  expect(new Set(boxes.map((box) => box.x)).size).toBeLessThanOrEqual(5);
  for (const [i, a] of boxes.entries()) {
    expect(
      boxes.slice(i + 1).filter((b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h),
    ).toEqual([]);
  }
  await findIdea(page, "direction 14");
  await expect(page.getByLabel("Idea title")).toHaveValue(/direction 14$/);
});

for (const theme of ["light", "dark"] as const) {
  for (const width of [1440, 640]) {
    test(`idea controls fit the map and editor at ${width} in ${theme}`, async ({ page, request }, testInfo) => {
      await page.setViewportSize({ width, height: width === 640 ? 460 : 900 });
      await page.emulateMedia({ colorScheme: theme, reducedMotion: "reduce" });
      await request.post(path, {
        data: { action: "create", title: "Try induction", anchor_claim_id: claim, proof_node_id: node },
      });
      await request.post(path, { data: { action: "create", title: "Compare the two bounds" } });
      await page.goto("/#session=fixture");
      await expect(page.locator(".project-canvas-idea-node")).toHaveCount(2);
      await page.waitForLoadState("networkidle");
      for (const card of await page.locator(".project-canvas-idea-node").all()) {
        await expect(card).toBeInViewport({ ratio: 0.99 });
      }
      const trigger = page.getByRole("button", { name: "Find research idea" });
      await expect(trigger).toBeInViewport();
      expect.soft(await layoutViolations(page)).toEqual([]);
      await page.screenshot({ path: testInfo.outputPath(`ideas-${width}-${theme}.png`) });
      await trigger.press("Enter");
      await page.getByRole("combobox", { name: "Search research ideas" }).press("Escape");
      await expect(trigger).toBeFocused();
      await findIdea(page, "Try induction");
      await expect(page.getByLabel("Idea title")).toBeVisible();
      expect.soft(await layoutViolations(page)).toEqual([]);
      await page.screenshot({ path: testInfo.outputPath(`editor-${width}-${theme}.png`) });
      await page.keyboard.press("Escape");
      await expect(page.getByLabel("Idea title")).toBeHidden();
      await expect(trigger).toBeFocused();
    });
  }
}
