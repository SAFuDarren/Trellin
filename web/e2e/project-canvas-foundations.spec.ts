import { expect, test, type Page } from "@playwright/test";
import type { ProjectCanvasFoundations } from "../src/api/projectCanvas";
import { layoutViolations } from "./layout-invariants";
import { FIXTURE_CLAIM_TITLE, mapClaim } from "./project-map";

const FIRST_CLAIM = "11111111-1111-4111-8111-111111111111";
const SECOND_CLAIM = "aaaaaaaa-0000-4000-8000-000000000001";
const SECOND_TITLE = "单射映射的复合";
const ASSUMPTION_ID = "33333333-3333-4333-8333-333333333333";
const DEFINITION_ID = "edededed-eded-4ded-8ded-edededededed";
const ASSUMPTION = "A shared frozen assumption";
const DEFINITION = "An earlier frozen definition";
const DEFINITION_SHA = "d".repeat(64);

const FOUNDATIONS: ProjectCanvasFoundations = {
  nodes: [
    {
      id: "item:" + ASSUMPTION_ID,
      kind: "hypothesis",
      title: ASSUMPTION,
      status: "stale",
      reference: { basis_version_id: ASSUMPTION_ID, version: 1, sha256: "a".repeat(64) },
    },
    {
      id: "item:" + DEFINITION_ID,
      kind: "definition",
      title: DEFINITION,
      status: "retired",
      reference: { basis_version_id: DEFINITION_ID, version: 2, sha256: DEFINITION_SHA },
    },
  ],
  edges: [
    { source: "item:" + ASSUMPTION_ID, target: FIRST_CLAIM },
    { source: "item:" + ASSUMPTION_ID, target: SECOND_CLAIM },
    { source: "item:" + DEFINITION_ID, target: FIRST_CLAIM },
  ],
};

async function interceptFoundations(page: Page) {
  const reads: string[] = [];
  await page.route("**/api/project-canvas/foundations", (route) => {
    reads.push(route.request().method());
    expect(route.request().headers()["x-rm-session"]).toBe("fixture");
    return route.fulfill({ json: FOUNDATIONS });
  });
  return reads;
}

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`shows one shared foundation and its read-only directed links above claims in ${colorScheme} mode`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme });
    const reads = await interceptFoundations(page);
    await page.goto("/#session=fixture");
    const canvas = page.locator(".project-canvas");
    const toggle = canvas.getByRole("button", { name: "Foundations", exact: true });
    const first = mapClaim(page, FIXTURE_CLAIM_TITLE);
    const second = mapClaim(page, SECOND_TITLE);
    await expect(first).toBeVisible();
    const savedPosition = await first.getAttribute("style");
    expect(reads).toEqual([]);

    await toggle.press("Space");
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    const assumption = canvas.getByRole("link", { name: ASSUMPTION, exact: true });
    const definition = canvas.getByRole("link", { name: DEFINITION, exact: true });
    await expect(assumption).toHaveCount(1);
    await expect(assumption).toHaveAccessibleDescription(new RegExp(`Used by .* ${SECOND_TITLE}`));
    await expect(assumption).toContainText("Needs recheck");
    await expect(definition).toContainText("Retired");
    await expect(canvas.locator("[data-basis-edge]")).toHaveCount(3);
    for (const target of [FIRST_CLAIM, SECOND_CLAIM]) {
      const edge = canvas.locator(`[data-basis-edge][data-source="item:${ASSUMPTION_ID}"][data-target="${target}"]`);
      await expect(edge).toHaveCSS("marker-end", /url\(/);
    }
    await expect(canvas.locator("[data-research-link]")).toHaveCount(0);
    for (const claim of [first, second]) {
      await expect(claim).toBeInViewport();
      const claimTop = (await claim.boundingBox())!.y;
      const box = (await assumption.boundingBox())!;
      expect(box.y + box.height).toBeLessThan(claimTop);
    }
    for (const viewport of [
      { width: 1440, height: 900 },
      { width: 1024, height: 768 },
      { width: 800, height: 600 },
    ]) {
      await page.setViewportSize(viewport);
      await expect.poll(() => layoutViolations(page)).toEqual([]);
    }
    expect(reads.every((method) => method === "GET")).toBe(true);
    await toggle.press("Space");
    await expect(assumption).toHaveCount(0);
    await expect(canvas.locator("[data-basis-edge]")).toHaveCount(0);
    await expect(first).toHaveAttribute("style", savedPosition!);
  });
}

test("opens the frozen version in the Library with its recorded basis users", async ({ page }) => {
  await interceptFoundations(page);
  await page.route("**/api/library/item?*", (route) => {
    expect(new URL(route.request().url()).searchParams.get("version")).toBe(DEFINITION_ID);
    return route.fulfill({
      json: {
        id: DEFINITION_ID,
        version: 2,
        sha256: DEFINITION_SHA,
        natural: "The exact statement from this definition version.",
        lean: "True",
        mode: "basis",
        available: false,
      },
    });
  });
  await page.goto("/#session=fixture");
  const canvas = page.locator(".project-canvas");
  await canvas.getByRole("button", { name: "Foundations", exact: true }).click();
  await canvas.getByRole("link", { name: DEFINITION, exact: true }).press("Enter");
  const inspector = page.getByRole("complementary", { name: DEFINITION, exact: true });
  await expect(inspector.getByRole("heading", { name: DEFINITION, exact: true })).toBeVisible();
  await expect(inspector.getByText("The exact statement from this definition version.")).toBeVisible();
  await expect(inspector.getByText(DEFINITION_SHA)).toBeHidden();
  await inspector.getByText("Technical details", { exact: true }).click();
  await expect(inspector.getByText(DEFINITION_SHA)).toBeVisible();
  await expect(inspector.getByText("Used by", { exact: true })).toBeVisible();
  await expect(inspector.getByRole("button", { name: FIXTURE_CLAIM_TITLE, exact: true })).toBeVisible();
  await expect(inspector.getByRole("button", { name: SECOND_TITLE, exact: true })).toHaveCount(0);
});

test("keeps claim placement available when the foundations endpoint is unavailable", async ({ page }) => {
  await page.route("**/api/project-canvas/foundations", (route) => route.fulfill({ status: 409, json: {} }));
  await page.goto("/#session=fixture");
  const canvas = page.locator(".project-canvas");
  await canvas.getByRole("button", { name: "Foundations", exact: true }).click();
  await expect(canvas.getByRole("status").filter({ hasText: "Could not load project foundations." })).toBeVisible();
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeVisible();
  await expect(canvas.locator("[data-basis-edge]")).toHaveCount(0);
});
