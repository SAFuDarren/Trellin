import { expect, test } from "@playwright/test";
import type { ProjectCanvasIntake } from "../src/api/projectCanvas";
import { FIXTURE_CLAIM_TITLE, mapClaim } from "./project-map";

const question = "How are tokens labeled?";
const definition = "A labeled token";
const theorem = "Tokens carry a label";
const proposal: ProjectCanvasIntake = {
  question,
  items: [
    {
      id: "i1",
      kind: "definition",
      label: definition,
      source: { file: "notes.md", quote: "Each token has a label." },
    },
    {
      id: "i2",
      kind: "theorem",
      label: theorem,
      source: { file: "paper.pdf", page: 3, quote: "The label of a token is unique." },
    },
  ],
  links: [{ prerequisite: "i1", dependent: "i2" }],
};

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test("a confirmed source proposal opens on an otherwise empty project map", async ({ page }) => {
  await page.route(/\/api\/(?:project-canvas\/)?claims$/, (route) =>
    route.fulfill({ json: { claims: [], claim_id: null } }),
  );
  await page.route("**/api/project-canvas/intake", (route) => {
    expect(route.request().headers()["x-rm-session"]).toBe("fixture");
    return route.fulfill({ json: { intake: proposal } });
  });
  await page.goto("/#session=fixture");
  const plot = page.locator(".project-canvas-plot");
  const card = plot.getByRole("button", { name: theorem, exact: true });
  await expect(plot.getByRole("button", { name: question, exact: true })).toContainText("Research question");
  await expect(plot.getByRole("button", { name: definition, exact: true })).toContainText("Suggested definition");
  await expect(card).toContainText("Suggested theorem");
  await expect(plot.getByRole("img", { name: `Suggested prerequisite for ${theorem}: ${definition}` })).toHaveCount(1);
  await card.press("Enter");
  const source = page.getByRole("dialog", { name: theorem, exact: true });
  await expect(source.getByText("paper.pdf, page 3")).toBeVisible();
  await expect(source.getByText("The label of a token is unique.")).toBeVisible();
  await expect(source.getByRole("listitem")).toHaveText(definition);
  await page.keyboard.press("Escape");
  await expect(source).toHaveCount(0);
  await expect(card).toBeFocused();
  await page.reload();
  await expect(card).toBeVisible();
  await expect(plot.locator("[data-claim-id]")).toHaveCount(0);
});

test("source suggestions use the existing map alongside recorded claims and links", async ({ page }) => {
  await page.route("**/api/project-canvas/intake", (route) => route.fulfill({ json: { intake: proposal } }));
  await page.goto("/#session=fixture");
  const recorded = mapClaim(page, FIXTURE_CLAIM_TITLE);
  const plot = page.locator(".project-canvas-plot");
  await expect(recorded).toBeVisible();
  await expect(plot.getByRole("button", { name: theorem, exact: true })).toBeVisible();
  await expect(plot.locator(".project-canvas-intake [data-claim-id]")).toHaveCount(0);
  await expect(plot.locator(".project-canvas-intake-link")).toHaveCount(1);
});
