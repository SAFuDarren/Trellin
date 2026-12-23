// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";

test("hidden #gallery renders shared UI primitives in light and dark without appearing in the rail (#226)", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));

  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/#session=fixture");
  await expect(page.locator("nav.rail").getByRole("link", { name: /gallery/i })).toHaveCount(0);

  await page.evaluate(() => {
    location.hash = "#gallery";
  });
  await expect(page.getByRole("heading", { level: 1, name: "UI primitives" })).toBeVisible();

  const linkButton = page.getByRole("link", { name: "Link button", exact: true });
  await expect(linkButton).toBeVisible();
  expect(await linkButton.evaluate((element) => getComputedStyle(element).textDecorationLine)).toBe("none");

  await page.getByRole("tab", { name: "States", exact: true }).click();
  await expect(page.getByRole("tab", { name: "States", exact: true })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("alert")).toHaveText("Use letters, numbers, or hyphens.");

  await page.getByRole("button", { name: "Open menu", exact: true }).click();
  await expect(page.getByRole("menuitem", { name: "Duplicate", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");

  await page.getByRole("button", { name: "Open popover", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Open popover" })).toBeVisible();
  await page.keyboard.press("Escape");

  await expect(page.getByRole("status").filter({ hasText: "Could not save layout." })).toBeVisible();

  await page.emulateMedia({ colorScheme: "dark" });
  await expect(page.getByRole("heading", { level: 1, name: "UI primitives" })).toBeVisible();
  expect(errors).toEqual([]);
});
