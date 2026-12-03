import { expect, test, type Page } from "@playwright/test";
import type { ResearchOffer } from "../src/api/squadRuns";
import { openProof } from "./project-map";

async function selectNote(page: Page) {
  await openProof(page);
  await page.locator(".graph-node", { has: page.locator(".node-title", { hasText: /^Proof obligation 2$/ }) }).click();
  await page
    .locator("summary")
    .filter({ hasText: /^Proof activity$/ })
    .click();
}

test("a saved proof note can offer independent Work directions after reopening the project", async ({
  page,
  request,
}) => {
  await request.post("/__reset", { data: {} });
  const workspace = "aaaa0000-0000-4000-8000-000000000001";
  const endpoint = "/api/v1/workspaces/" + workspace + "/research-issues";
  const initial = {
    revision: crypto.randomUUID(),
    text: "Which cases need checking?",
    updated_at: "2026-10-10T10:00:00Z",
  };
  let saved = initial;
  let source: { node_id: string; claim_id: string } | undefined;
  const previews: string[] = [];
  const offers = new Map<string, ResearchOffer>();
  let recoveryReads = 0;
  let postCount = 0;
  const executionRequests: string[] = [];

  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), review_identity: { workspace_id: workspace } },
    });
  });
  await page.route(/\/api\/activity\?claim=/, async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), guidance_channels: [], proof_draft_available: true },
    });
  });
  await page.route(/\/api\/proof-drafts(?:\?|$)/, async (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON();
      expect(body.expected_revision).toBe(saved.revision);
      source = { node_id: body.node_id, claim_id: body.claim_id };
      saved = { ...initial, text: body.text, revision: crypto.randomUUID() };
    }
    await route.fulfill({ json: { draft: saved } });
  });
  await page.route("**" + endpoint + "/preview", async (route) => {
    const direction = route.request().postDataJSON();
    expect(direction.proof_note).toEqual({ ...source, draft_revision: saved.revision });
    expect(direction).not.toHaveProperty("question");
    previews.push(direction.title);
    await route.fulfill({ json: { draft: { ...direction, question: saved.text, claim_id: source!.claim_id } } });
  });
  await page.route("**" + endpoint, async (route) => {
    if (route.request().method() === "GET") {
      expect(route.request().headers()["x-rm-session"]).toBe("fixture-rotated");
      recoveryReads++;
      await route.fulfill({ json: { items: [...offers.values()], next_cursor: null } });
      return;
    }
    postCount++;
    const body = route.request().postDataJSON();
    const id = route.request().headers()["idempotency-key"]!;
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(body.direction.proof_note).toEqual({ ...source, draft_revision: saved.revision });
    expect(body.direction).not.toHaveProperty("question");
    const issue: ResearchOffer = {
      id,
      created_at: initial.updated_at,
      inputs: [],
      input_status: "ready",
      direction: { ...body.direction, question: saved.text, claim_id: source!.claim_id },
    };
    offers.set(id, issue);
    if (postCount === 2) {
      await route.abort("connectionreset");
      return;
    }
    await route.fulfill({
      status: 201,
      json: { issue },
    });
  });
  await page.route("**/api/squad-runs?offer=*", (route) => route.fulfill({ json: { available: false, runs: [] } }));
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && /^\/api\/(guidance|agent-work|squad-runs|conversations)(?:\/|$)/.test(path)) {
      executionRequests.push(path);
    }
  });

  await page.goto("/#session=fixture");
  await selectNote(page);
  const note = page.getByRole("textbox", { name: "Proof opinion" });
  const issue = page.getByRole("button", { name: "Offer a research direction" });
  await expect(note).toHaveValue(initial.text);
  await note.fill("Does each independent fixture satisfy the condition?");
  await expect(issue).toHaveCount(0);
  await page.getByRole("button", { name: "Save draft" }).click();
  await expect(issue).toBeVisible();
  expect(saved.revision).not.toBe(initial.revision);

  await page.reload();
  await selectNote(page);
  await expect(note).toHaveValue(saved.text);
  await issue.click();
  const directions = ["Repeat the fixture check", "Trace the assumption"];
  for (const [index, title] of directions.entries()) {
    if (index) await page.getByRole("button", { name: "Prepare another direction" }).click();
    await page.getByLabel("Direction title").fill(title);
    await page.getByLabel("Expected deliverable").fill("A reproducible check");
    await page.getByLabel("Acceptance criteria").fill("Cover the recorded fixture");
    await page.getByLabel("Required capability IDs").fill("work.read");
    await page.getByRole("button", { name: "Preview direction" }).click();
    await expect(page.getByRole("region", { name: "Preview direction" })).toContainText(saved.text);
    expect(offers.size).toBe(index);
    await page.getByRole("button", { name: "Offer this direction" }).click();
    if (index === 1) {
      await expect(page.getByRole("button", { name: "Retry the same offer" })).toBeVisible();
      saved = { ...saved, text: "A different saved question", revision: crypto.randomUUID() };
      await page.goto("/?reopen#session=fixture-rotated");
      const recover = page.getByRole("button", { name: "Check pending Work offers" });
      await expect(recover).toBeVisible();
      expect(recoveryReads).toBe(0);
      await recover.click();
    }
    const receipt = page.getByRole("status").filter({ hasText: "Work issue recorded" });
    await expect(receipt).toBeVisible();
    const id = [...offers.keys()][index]!;
    await expect(receipt).toContainText(id);
    const link = receipt.getByRole("link", { name: "Open Work issue " + id });
    const target = "#agent-work/research-issues/offer/" + id;
    await expect(link).toHaveAttribute("href", target);
    if (index === 1) {
      expect(recoveryReads).toBe(1);
      await link.click();
      await expect(page).toHaveURL(new RegExp(target + "$"));
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
      await expect(page.getByText(offers.get(id)!.direction.question, { exact: true })).toBeVisible();
      await expect(page.getByText(saved.text, { exact: true })).toHaveCount(0);
    }
  }
  expect(recoveryReads).toBeGreaterThanOrEqual(2);
  expect(postCount).toBe(2);
  expect(previews).toEqual(directions);
  expect([...offers.values()].map((offer) => offer.direction.title)).toEqual(directions);
  expect(executionRequests).toEqual([]);
});
