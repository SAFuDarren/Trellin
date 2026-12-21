import { expect, test } from "@playwright/test";
import { FIXTURE_CLAIM_TITLE, mapClaim } from "./project-map";

const CLAIM_ID = "11111111-1111-4111-8111-111111111111";

test("Add theorem uses a compact two-step composer with chips, shortcut, Add another, and Review draft link (#167)", async ({
  page,
}) => {
  const posts: Record<string, unknown>[] = [];
  await page.route("**/api/theorems", async (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON() as Record<string, unknown>;
      posts.push(body);
      await route.fulfill({ json: { kind: "goal", status: "open", claim_id: CLAIM_ID } });
      return;
    }
    await route.fulfill({
      json: {
        claim_codes: true,
        drafts: [
          {
            id: "draft-1",
            sha256: "a".repeat(64),
            title: "Pending library lemma",
            wording: "A draft waiting in Review.",
            lean: "∀ n : Nat, n = n",
            source: "",
          },
        ],
      },
    });
  });

  await page.goto("/#session=fixture");
  await page.getByRole("button", { name: "Add to project", exact: true }).click();
  await page.getByRole("menuitem", { name: "New theorem…", exact: true }).click();

  const dialog = page.getByRole("dialog", { name: "New theorem", exact: true });
  await expect(dialog).toBeVisible();
  // Pending drafts moved out of the create dialog into a compact Review link.
  await expect(dialog.getByText("Pending library lemma")).toHaveCount(0);
  await expect(dialog.getByRole("link", { name: "Open Review", exact: true })).toHaveAttribute("href", "#review");

  // Chips sit at the bottom: kind chip, optional code chip, destination chip.
  await expect(dialog.getByRole("button", { name: "How to record it", exact: true })).toBeVisible();
  await expect(dialog.getByRole("button", { name: "Claim code", exact: true })).toBeVisible();
  await expect(dialog.getByText("Current project", { exact: true })).toBeVisible();

  await dialog.getByRole("textbox", { name: "Title" }).fill("Commutativity sample");
  await dialog.getByRole("textbox", { name: "Mathematical statement in your own words" }).fill("Addition commutes.");
  await dialog.getByRole("textbox", { name: "Lean proposition" }).fill("∀ a b : Nat, a + b = b + a");
  await dialog.getByLabel("Add another").check();

  // Keyboard submit advances to the explicit confirmation step without posting yet.
  await dialog.getByRole("textbox", { name: "Lean proposition" }).press("Control+Enter");
  expect(posts).toEqual([]);
  await expect(dialog.getByRole("checkbox", { name: /expresses my intended theorem/ })).toBeVisible();

  await dialog.getByRole("checkbox", { name: /expresses my intended theorem/ }).check();
  await dialog.getByLabel("Your name").fill("Reviewer");
  await dialog.getByLabel("Reason").fill("Matches the intended theorem");
  await dialog.getByRole("button", { name: /Confirm statement and add goal/ }).click();

  await expect.poll(() => posts.length).toBe(1);
  expect(posts[0]).toMatchObject({
    kind: "goal",
    confirmed: true,
    title: "Commutativity sample",
    actor: "Reviewer",
    reason: "Matches the intended theorem",
  });
  // Add another keeps the composer open with the chips preserved and fields cleared.
  await expect(dialog).toBeVisible();
  await expect(dialog.getByRole("textbox", { name: "Title" })).toHaveValue("");
  await expect(dialog.getByRole("button", { name: "How to record it", exact: true })).toBeVisible();
  await expect(dialog.getByLabel("Add another")).toBeChecked();
});

test("Proof task starts and stops persistently from the claim inspector (#167)", async ({ page }) => {
  let state: "ready" | "running" = "ready";
  const actions: string[] = [];
  await page.route("**/api/proof-task?*", (route) =>
    route.fulfill({
      json: {
        claim_id: CLAIM_ID,
        title: FIXTURE_CLAIM_TITLE,
        state: state === "running" ? "running" : "idle",
        blocker: null,
        can_start: state === "ready",
        can_stop: state === "running",
        local_model_allowed: false,
        scope: { token: "tok-1", proposition: "∀ n : Nat, n + 0 = n", basis: [], omitted_basis: 0 },
        decisions: [],
        policy: state === "running" ? { id: "pol-1", model_rounds: 0, state: "running" } : null,
        receipt: null,
        adopted: false,
      },
    }),
  );
  await page.route("**/api/proof-task/start", (route) => {
    actions.push("start");
    state = "running";
    return route.fulfill({ json: { policy_id: "pol-1" } });
  });
  await page.route("**/api/proof-task/stop", (route) => {
    actions.push("stop");
    state = "ready";
    return route.fulfill({ json: { policy_id: "pol-1" } });
  });

  await page.goto("/#session=fixture");
  await mapClaim(page, FIXTURE_CLAIM_TITLE).click();
  const inspector = page.locator("#review");
  const disclosure = inspector.locator("details.inspector-proof-task");
  await disclosure.locator("summary").click();
  await expect(disclosure).toContainText("∀ n : Nat, n + 0 = n");

  await disclosure.getByLabel("Reason").fill("Start local check");
  await disclosure.getByRole("checkbox").check();
  await disclosure.getByRole("button", { name: /Authorize and start/ }).click();
  await expect.poll(() => actions).toEqual(["start"]);

  await disclosure.getByLabel("Reason for stopping").fill("Stop local check");
  await disclosure.getByRole("button", { name: /Stop proof task/ }).click();
  await expect.poll(() => actions).toEqual(["start", "stop"]);
});
