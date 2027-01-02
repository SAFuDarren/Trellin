import { expect, test, type Page } from "@playwright/test";

async function openSettings(page: Page) {
  await page.goto("/#session=fixture");
  await page.locator("nav.rail").getByRole("link", { name: "Settings", exact: true }).click();
  await expect(page.getByRole("searchbox", { name: "Search settings" })).toBeVisible();
}

test("font size, row density, and higher contrast apply on html and reset cleanly", async ({ page }) => {
  await openSettings(page);
  const appearance = page.getByRole("region", { name: "Appearance", exact: true });
  await appearance.getByRole("checkbox", { name: "Higher contrast" }).check();
  await appearance.getByRole("button", { name: "Large", exact: true }).click();
  await appearance.getByRole("button", { name: "Compact", exact: true }).click();

  await expect(page.locator("html")).toHaveAttribute("data-contrast", "high");
  await expect(page.locator("html")).toHaveAttribute("data-font-size", "large");
  await expect(page.locator("html")).toHaveAttribute("data-density", "compact");

  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-contrast", "high");
  await expect(page.locator("html")).toHaveAttribute("data-font-size", "large");
  await expect(page.locator("html")).toHaveAttribute("data-density", "compact");

  await appearance.getByRole("button", { name: "Reset appearance", exact: true }).click();
  await expect(page.locator("html")).not.toHaveAttribute("data-contrast", "high");
  await expect(page.locator("html")).not.toHaveAttribute("data-font-size", /.+/);
  await expect(page.locator("html")).not.toHaveAttribute("data-density", /.+/);
});

test("shortcut rebinding updates live palette trigger and restores defaults", async ({ page }) => {
  await openSettings(page);
  const search = page.getByRole("searchbox", { name: "Search settings" });
  await search.fill("rebind");
  await page
    .getByRole("list", { name: "Settings search results" })
    .getByRole("link", { name: /Keyboard shortcuts/ })
    .click();

  const shortcuts = page.getByRole("region", { name: "Keyboard shortcuts", exact: true });
  await shortcuts.getByRole("button", { name: "Rebind Command palette" }).click();
  await page.keyboard.press("Control+P");
  await expect(shortcuts).toContainText(/Ctrl\+P|⌘P/);

  // Rebound shortcut opens the command palette live.
  await page.keyboard.press("Control+P");
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Command palette" })).toBeHidden();

  await shortcuts.getByRole("button", { name: "Restore defaults", exact: true }).click();
  await expect(shortcuts).toContainText(/Ctrl\+K|⌘K/);
});

test("personal and project Agent context are explicitly labelled and previewable", async ({ page }) => {
  await openSettings(page);
  const profile = page.getByRole("region", { name: "Researcher profile", exact: true });
  await profile.getByLabel("Display name").fill("Dr. Lin");
  await profile.getByLabel("About you (Agent context)").fill("Prefer direct counterexample checks first.");

  const project = page.getByRole("region", { name: "Project identity and Agent context", exact: true });
  await project.getByLabel("Claim code prefix").fill("THM");
  await project
    .getByLabel("Shared research context for Agents")
    .fill("All Markov chains are finite-state and irreducible.");

  await project.getByRole("button", { name: "Preview Agent context", exact: true }).click();
  const preview = project.getByRole("region", { name: "Agent context preview", exact: true });
  await expect(preview).toContainText("Dr. Lin");
  await expect(preview).toContainText("Prefer direct counterexample checks first.");
  await expect(preview).toContainText("Claim prefix: THM");
  await expect(preview).toContainText("All Markov chains are finite-state and irreducible.");
  await expect(preview).toContainText("Stays local only");

  // Unchecking project context immediately excludes it from the explicit preview.
  await project.getByRole("checkbox", { name: "Include project context in Agent runs" }).uncheck();
  await expect(preview).not.toContainText("All Markov chains are finite-state and irreducible.");
  await expect(preview).toContainText("Prefer direct counterexample checks first.");
});
