import { expect, test } from "@playwright/test";

test("opens resources in tabs with deduplication, per-tab history, pinning, shortcuts, and reload restore (#246)", async ({
  page,
}) => {
  await page.goto("/#session=fixture");
  await expect(page.locator("nav.rail")).toBeVisible();

  // Tab bar is hidden on a single fresh tab so single-page layout stays uncluttered.
  await expect(page.locator(".workbench-tab-bar")).toHaveCount(0);

  // Meta/Ctrl-click opens Claims and Review in separate tabs.
  const modifier = process.platform === "darwin" ? "Meta" : "Control";
  await page
    .locator("nav.rail")
    .getByRole("link", { name: /^Work/ })
    .click({ modifiers: [modifier] });
  await expect(page.locator(".workbench-tab-bar")).toBeVisible();
  await expect(page.locator(".workbench-tab-bar [role='tab']")).toHaveCount(2);

  await page
    .locator("nav.rail")
    .getByRole("link", { name: /^Team/ })
    .click({ modifiers: [modifier] });
  await expect(page.locator(".workbench-tab-bar [role='tab']")).toHaveCount(3);

  // Opening an already-open destination focuses the existing tab instead of duplicating it.
  await page
    .locator("nav.rail")
    .getByRole("link", { name: /^Work/ })
    .click({ modifiers: [modifier] });
  await expect(page.locator(".workbench-tab-bar [role='tab']")).toHaveCount(3);
  await expect(page.locator(".workbench-tab-bar [role='tab']").nth(1)).toHaveAttribute("aria-selected", "true");

  // Navigate inside the active tab and verify Back/Forward per-tab history.
  await page.locator(".section-nav").getByRole("link", { name: "Library", exact: true }).click();
  await expect(page).toHaveURL(/#library/);
  await page.locator(".workbench-tab-bar").getByRole("button", { name: "Back in tab", exact: true }).click();
  await expect(page).toHaveURL(/#claims/);
  await page.locator(".workbench-tab-bar").getByRole("button", { name: "Forward in tab", exact: true }).click();
  await expect(page).toHaveURL(/#library/);

  // Pin the third tab so it moves to the front, then reload and verify tabs are restored.
  const thirdTab = page.locator(".workbench-tab-item").nth(2);
  await thirdTab.getByRole("button", { name: /^Pin tab/ }).click();
  await expect(page.locator(".workbench-tab-item").first()).toHaveAttribute("data-pinned", "true");

  await page.reload();
  await expect(page.locator(".workbench-tab-bar")).toBeVisible();
  await expect(page.locator(".workbench-tab-bar [role='tab']")).toHaveCount(3);
  await expect(page.locator(".workbench-tab-item").first()).toHaveAttribute("data-pinned", "true");

  // Close active tab with the close button and verify remaining count drops to 2.
  const activeItem = page.locator(".workbench-tab-item[data-active='true']");
  await activeItem.getByRole("button", { name: /^Close tab/ }).click();
  await expect(page.locator(".workbench-tab-bar [role='tab']")).toHaveCount(2);
});
