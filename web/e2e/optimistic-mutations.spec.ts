// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";
import { FIXTURE_CLAIM_TITLE, mapClaim } from "./project-map";

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("card move updates optimistically, rolls back on failure, and reset layout supports Undo", async ({ page }) => {
  let failMove = true;
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });

  await page.route("**/api/project-canvas", async (route) => {
    if (route.request().method() === "POST" && route.request().postDataJSON().action === "move" && failMove) {
      await gate;
      await route.fulfill({ status: 503, json: { error: "project_canvas.unavailable" } });
      return;
    }
    await route.continue();
  });

  await page.goto("/#session=fixture");
  const card = mapClaim(page, FIXTURE_CLAIM_TITLE);
  await expect(card).toBeVisible();
  const position = () =>
    card.evaluate((element) => ({ x: parseFloat(element.style.left), y: parseFloat(element.style.top) }));
  const original = await position();

  // Trigger a keyboard card move: should paint immediately before the 503 response settles.
  await card.press("Shift+F10");
  await page.getByRole("menuitem", { name: "Move card", exact: true }).press("Enter");
  await card.press("Shift+ArrowRight");
  await card.press("Enter");
  await expect.poll(position).toEqual({ x: original.x + 32, y: original.y });

  // Release the failed request: position must roll back and show the reload alert.
  release();
  await expect(page.getByRole("alert").filter({ hasText: "Reload" })).toBeVisible();
  await expect.poll(position).toEqual(original);

  // Move succeeds now.
  failMove = false;
  await card.press("Shift+F10");
  await page.getByRole("menuitem", { name: "Move card", exact: true }).press("Enter");
  await card.press("Shift+ArrowRight");
  await card.press("Enter");
  const moved = { x: original.x + 32, y: original.y };
  await expect.poll(position).toEqual(moved);

  // Reset layout shows the Undo toast; clicking Undo restores the saved position and persists.
  const resetButton = page.getByRole("button", { name: "Reset layout", exact: true });
  await expect(resetButton).toBeVisible();
  await resetButton.click();
  await expect.poll(position).toEqual(original);

  const feedback = page.locator(".workbench-action-feedback");
  const undoToast = feedback
    .locator(".workbench-action-toast")
    .filter({ hasText: "Card positions reset to derivation layout." });
  await expect(undoToast).toBeVisible();
  await undoToast.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(feedback.getByText("Card positions restored.", { exact: true })).toBeVisible();
  await expect.poll(position).toEqual(moved);

  await page.reload();
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeVisible();
  await expect.poll(position).toEqual(moved);
});
