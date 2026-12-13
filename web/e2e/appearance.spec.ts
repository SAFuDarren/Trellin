import { expect, test, type Page } from "@playwright/test";
import { layoutViolations } from "./layout-invariants";
import { FIXTURE_CLAIM_TITLE, mapClaim } from "./project-map";

const STORAGE_KEY = "trellin.appearance";

async function openSettings(page: Page) {
  await page.goto("/#session=fixture");
  await page.locator("nav.rail").getByRole("link", { name: "Settings", exact: true }).click();
  await expect(page.getByRole("searchbox", { name: "Search settings" })).toBeVisible();
}

function theme(page: Page, name: string) {
  return page.getByRole("radiogroup", { name: "Color theme" }).getByRole("radio", { name, exact: true });
}

async function expectMap(page: Page, scheme: "light" | "dark") {
  // An override must reach the actual canvas and its selected card, not only the form.
  const light = scheme === "light";
  await expect(page.locator("html")).toHaveCSS("color-scheme", scheme);
  await expect(page.locator(".project-map-area")).toHaveCSS(
    "background-color",
    light ? "rgb(243, 242, 237)" : "rgb(23, 23, 23)",
  );
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toHaveCSS(
    "border-top-color",
    light ? "rgb(22, 35, 63)" : "rgb(164, 183, 223)",
  );
}

test("system changes, overrides and reset update an open map in another tab", async ({ page, context }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await openSettings(page);
  await expect(theme(page, "System")).toBeChecked();
  const map = await context.newPage();
  await map.emulateMedia({ colorScheme: "light", reducedMotion: "no-preference" });
  await map.goto("/#session=fixture");
  await expectMap(map, "light");
  await map.emulateMedia({ colorScheme: "dark" });
  await expectMap(map, "dark");

  await theme(page, "Light").check();
  await expect(page.locator("html")).toHaveCSS("color-scheme", "light");
  await expectMap(map, "light");
  await map.emulateMedia({ colorScheme: "light" });
  await theme(page, "Dark").check();
  await expectMap(map, "dark");
  await page.getByRole("checkbox", { name: "Reduce motion" }).check();
  await expect(mapClaim(map, FIXTURE_CLAIM_TITLE)).toHaveCSS("transition-duration", /^0s(, 0s)*$/);
  await map.reload();
  await expectMap(map, "dark");
  await page.getByRole("button", { name: "Reset appearance" }).click();
  await expect(theme(page, "System")).toBeChecked();
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  await expectMap(map, "light");
  await expect(mapClaim(map, FIXTURE_CLAIM_TITLE)).toHaveCSS("transition-duration", /0\.15s/);
  expect(await page.evaluate((key) => localStorage.getItem(key), STORAGE_KEY)).toBeNull();
});

test("keyboard search reaches appearance and either motion preference removes transitions", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light", reducedMotion: "no-preference" });
  await openSettings(page);
  const search = page.getByRole("searchbox", { name: "Search settings" });
  await search.fill("reduce motion");
  const entry = page
    .getByRole("list", { name: "Settings search results" })
    .getByRole("link", { name: "Appearance Personal" });
  await search.press("Tab");
  await expect(entry).toBeFocused();
  await entry.press("Enter");
  await expect(page).toHaveURL(/#settings\/appearance$/);
  await expect(page.getByRole("heading", { name: "Appearance", exact: true })).toBeFocused();
  await page.keyboard.press("Tab");
  await expect(theme(page, "System")).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  await expect(theme(page, "Dark")).toBeChecked();
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  await page.keyboard.press("Tab");
  const motion = page.getByRole("checkbox", { name: "Reduce motion" });
  const reset = page.getByRole("button", { name: "Reset appearance" });
  await expect(motion).toBeFocused();
  await expect(reset).toHaveCSS("transition-duration", /0\.15s/);
  await page.keyboard.press("Space");
  await expect(motion).toBeChecked();
  await expect(reset).toHaveCSS("transition-duration", /^0s(, 0s)*$/);
  expect(await page.evaluate((key) => JSON.parse(localStorage.getItem(key) ?? "null"), STORAGE_KEY)).toEqual({
    theme: "dark",
    reduceMotion: true,
  });
  await page.reload();
  await expect(motion).toBeChecked();
  await expect(theme(page, "Dark")).toBeChecked();
  await expect(reset).toHaveCSS("transition-duration", /^0s(, 0s)*$/);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await reset.click();
  await expect(motion).not.toBeChecked();
  await expect(reset).toHaveCSS("transition-duration", /^0s(, 0s)*$/);
  await page.emulateMedia({ reducedMotion: "no-preference" });
  await expect(reset).toHaveCSS("transition-duration", /0\.15s/);
});

test("compact appearance controls stay readable and searchable when switching languages", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  await page.emulateMedia({ colorScheme: "dark" });
  await openSettings(page);
  await theme(page, "Light").check();
  await page.getByRole("checkbox", { name: "Reduce motion" }).check();
  expect(await layoutViolations(page)).toEqual([]);
  await page.getByRole("button", { name: "简体中文", exact: true }).click();
  const search = page.getByRole("searchbox", { name: "搜索设置" });
  await search.fill("减少动态效果");
  const results = page.getByRole("list", { name: "设置搜索结果" });
  await expect(results.getByRole("radio", { name: "浅色" })).toBeChecked();
  await expect(results.getByRole("checkbox", { name: "减少动态效果" })).toBeChecked();
  await results.getByRole("button", { name: "恢复默认外观" }).click();
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  await expect(results.getByRole("checkbox", { name: "减少动态效果" })).not.toBeChecked();
  await results.getByRole("radio", { name: "浅色" }).check();
  await results.getByRole("checkbox", { name: "减少动态效果" }).check();
  await expect(search).toHaveValue("减少动态效果");
  await expect(page.locator("html")).toHaveCSS("color-scheme", "light");
  expect(await layoutViolations(page)).toEqual([]);
  await results.getByRole("link", { name: /外观/ }).click();
  await expect(page.getByRole("heading", { name: "外观", exact: true })).toBeFocused();
  const group = page.getByRole("radiogroup", { name: "颜色主题" });
  await expect(group.getByRole("radio", { name: "浅色" })).toBeChecked();
  await expect(page.getByRole("checkbox", { name: "减少动态效果" })).toBeChecked();
  await page.getByRole("button", { name: "恢复默认外观" }).click();
  await expect(group.getByRole("radio", { name: "跟随系统" })).toBeChecked();
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  expect(await layoutViolations(page)).toEqual([]);
});

test("invalid saved appearance falls back to system and can be replaced", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.addInitScript((key) => {
    if (localStorage.getItem(key) === null) localStorage.setItem(key, "{");
  }, STORAGE_KEY);
  await openSettings(page);
  await expect(theme(page, "System")).toBeChecked();
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  await theme(page, "Light").check();
  await page.reload();
  await expect(theme(page, "Light")).toBeChecked();
  await expect(page.locator("html")).toHaveCSS("color-scheme", "light");
});

test("blocked local storage leaves appearance usable and reports unsaved changes", async ({ page }) => {
  await page.addInitScript(() => {
    Object.defineProperty(window, "localStorage", {
      get() {
        throw new DOMException("Storage blocked", "SecurityError");
      },
    });
  });
  await page.emulateMedia({ colorScheme: "light" });
  await openSettings(page);
  await theme(page, "Dark").check();
  const appearance = page.getByRole("region", { name: "Appearance", exact: true });
  await expect(appearance.getByRole("status")).toContainText(/not saved/i);
  await expect(page.locator("html")).toHaveCSS("color-scheme", "dark");
  await page.locator("nav.rail").getByRole("link", { name: "Home", exact: true }).click();
  await expectMap(page, "dark");
  await page.reload();
  await expectMap(page, "light");
});
