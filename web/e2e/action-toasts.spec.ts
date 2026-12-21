// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";
import { mapClaim, openAddEntry, openProof, THEOREM_ENTRY } from "./project-map";

const NEW_GOAL = {
  id: "cccccccc-0000-4000-8000-000000000001",
  title: "Recorded toast theorem",
  status: "open",
  domain: "lean-core",
};

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("recorded theorem shows a success toast with View and never Undo, clear of zoom controls and dock", async ({
  page,
}) => {
  let recorded = false;
  await page.route(/\/api\/(?:project-canvas\/)?claims$/, async (route) => {
    const response = await route.fetch();
    const original = await response.json();
    await route.fulfill({
      response,
      json: { ...original, claims: recorded ? [NEW_GOAL, ...original.claims] : original.claims },
    });
  });
  await page.route("**/api/theorems", async (route) => {
    if (route.request().method() === "GET") {
      await route.fulfill({ json: { drafts: [] } });
      return;
    }
    recorded = true;
    await route.fulfill({ json: { kind: "goal", status: "open", claim_id: NEW_GOAL.id } });
  });
  await page.route("**/api/graph?*", async (route) => {
    const id = new URL(route.request().url()).searchParams.get("claim");
    if (id === NEW_GOAL.id) {
      const goalId = "goal:" + NEW_GOAL.id;
      await route.fulfill({
        json: {
          claim: NEW_GOAL,
          focus_id: goalId,
          nodes: [{ id: goalId, kind: "goal", title: NEW_GOAL.title, status: "open" }],
          edges: [],
        },
      });
      return;
    }
    await route.continue();
  });

  await page.goto("/#session=fixture");
  await openProof(page);
  await openAddEntry(page, THEOREM_ENTRY);
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Title", { exact: true }).fill(NEW_GOAL.title);
  await dialog.getByLabel("Mathematical statement in your own words").fill("Every natural number equals itself.");
  await dialog.getByLabel("Lean proposition", { exact: true }).fill("∀ n : Nat, n = n");
  await dialog.getByRole("button", { name: "Review & confirm" }).click();
  await dialog.getByLabel("Your name").fill("Fixture reviewer");
  await dialog.getByLabel("Reason").fill("Checked the proposition");
  await dialog.getByLabel("The Lean proposition expresses my intended theorem, including its premises.").check();
  await dialog.getByRole("button", { name: "Confirm statement and add goal" }).click();

  const toast = page.locator('.workbench-action-toast[data-tone="success"]').filter({ hasText: "Theorem added." });
  await expect(toast).toBeVisible();
  await expect(toast.getByRole("button", { name: "Undo", exact: true })).toHaveCount(0);

  const toastBounds = (await toast.boundingBox())!;
  const footerBounds = (await page.getByRole("contentinfo", { name: "Agent chat", exact: true }).boundingBox())!;
  expect(toastBounds.y + toastBounds.height).toBeLessThanOrEqual(footerBounds.y);

  await toast.getByRole("button", { name: "View on project map", exact: true }).click();
  await expect(mapClaim(page, NEW_GOAL.title)).toHaveAttribute("aria-pressed", "true");
  await expect(toast).toHaveCount(0);
});

test("failed canvas move shows an error toast with Retry that replays safely without covering zoom controls", async ({
  page,
}) => {
  let failOnce = true;
  await page.route("**/api/project-canvas", async (route) => {
    if (route.request().method() === "POST" && route.request().postDataJSON().action === "move" && failOnce) {
      failOnce = false;
      await route.fulfill({ status: 503, json: { error: "project_canvas.unavailable" } });
      return;
    }
    await route.continue();
  });

  await page.goto("/#session=fixture");
  const card = mapClaim(page, "自然数加零的对称性");
  await expect(card).toBeVisible();
  const position = () =>
    card.evaluate((element) => ({ x: parseFloat(element.style.left), y: parseFloat(element.style.top) }));
  const original = await position();

  await card.press("Shift+F10");
  await page.getByRole("menuitem", { name: "Move card", exact: true }).press("Enter");
  await card.press("Shift+ArrowRight");
  await card.press("Enter");

  const errorToast = page.locator('.workbench-action-toast[data-tone="error"][role="status"]');
  await expect(errorToast).toBeVisible();
  await expect.poll(position).toEqual(original);

  const toastBounds = (await errorToast.boundingBox())!;
  const zoomBounds = (await page
    .locator(".project-canvas")
    .getByRole("group", { name: "Zoom", exact: true })
    .boundingBox())!;
  const footerBounds = (await page.getByRole("contentinfo", { name: "Agent chat", exact: true }).boundingBox())!;
  expect(toastBounds.y + toastBounds.height).toBeLessThanOrEqual(zoomBounds.y);
  expect(toastBounds.y + toastBounds.height).toBeLessThanOrEqual(footerBounds.y);

  await errorToast.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(errorToast).toHaveCount(0);
  await expect.poll(position).toEqual({ x: original.x + 32, y: original.y });
});
