import { expect, test, type Page } from "@playwright/test";
import type { ResearchOffer } from "../src/api/squadRuns";
import { openProof } from "./project-map";
import { mockSquadReads, sampleSquad } from "./squad-fixture";
import { previewFixture } from "./squad-run-fixture";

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
  let newerIssues: ResearchOffer[] = [];
  let postCount = 0;
  const executionRequests: string[] = [];
  const selectedInput = { reference_id: "17111111-1111-4111-8111-111111111111", sha256: "a".repeat(64) };
  const unselectedInput = { reference_id: "18111111-1111-4111-8111-111111111111", sha256: "b".repeat(64) };
  const selectedPath = "notes/experiment.md";
  const squadPreviews: string[] = [];
  let inventoryReads = 0;

  await mockSquadReads(page, () => [sampleSquad]);
  await page.route("**/api/source-observations?view=work-inputs", (route) => {
    inventoryReads++;
    return route.fulfill({
      json: {
        source_id: workspace,
        revision: "19111111-1111-4111-8111-111111111111",
        status: "available",
        files: [
          { ...selectedInput, path: selectedPath, status: "unchanged" },
          { ...unselectedInput, path: "notes/independent.md", status: "unchanged" },
        ],
      },
    });
  });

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
  await page.route("**" + endpoint + "/*", (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const id = new URL(route.request().url()).pathname.split("/").at(-1)!;
    expect(route.request().headers()["x-rm-session"]).toBe("fixture-rotated");
    recoveryReads++;
    const issue = offers.get(id);
    if (!issue) return route.fulfill({ status: 404, json: { error: { code: "research_issue.not_found" } } });
    return route.fulfill({ json: { issue } });
  });
  await page.route("**" + endpoint, async (route) => {
    if (route.request().method() === "GET") {
      const items = [...newerIssues, ...offers.values()].slice(0, 100);
      await route.fulfill({ json: { items, next_cursor: null } });
      return;
    }
    postCount++;
    const body = route.request().postDataJSON();
    const id = route.request().headers()["idempotency-key"]!;
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    expect(body.direction.proof_note).toEqual({ ...source, draft_revision: saved.revision });
    expect(body.direction).not.toHaveProperty("question");
    if (postCount === 1) expect(body).not.toHaveProperty("inputs");
    else expect(body.inputs).toEqual([selectedInput]);
    const issue: ResearchOffer = {
      id,
      created_at: initial.updated_at,
      inputs: (body.inputs ?? []).map((input: typeof selectedInput) => ({ source_id: workspace, ...input })),
      input_status: "ready",
      direction: { ...body.direction, question: saved.text, claim_id: source!.claim_id },
    };
    offers.set(id, issue);
    if (postCount === 2) {
      newerIssues = Array.from({ length: 100 }, (_, index) => ({
        ...issue,
        id: crypto.randomUUID(),
        direction: { ...issue.direction, title: "Newer issue " + (index + 1) },
      }));
      await route.abort("connectionreset");
      return;
    }
    await route.fulfill({
      status: 201,
      json: { issue },
    });
  });
  await page.route("**/api/squad-runs?offer=*", (route) => route.fulfill({ json: { available: true, runs: [] } }));
  await page.route("**/api/squad-runs/preview", (route) => {
    const draft = route.request().postDataJSON();
    const offer = offers.get(draft.offer_id)!;
    expect(draft).toEqual({ run_id: expect.any(String), squad_id: sampleSquad.id, offer_id: offer.id });
    expect(offer.inputs).toEqual([{ source_id: workspace, ...selectedInput }]);
    squadPreviews.push(offer.id);
    const fixture = previewFixture(draft);
    return route.fulfill({
      json: {
        ...fixture,
        plan: {
          ...fixture.plan,
          workspace_id: workspace,
          offer: { ...fixture.plan.offer, id: offer.id, inputs: offer.inputs },
        },
        outgoing: { ...fixture.outgoing, direction: offer.direction, input_pins: offer.inputs },
      },
    });
  });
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
    await page.getByLabel("Required capability IDs").fill(index ? "work.read, input-content.read" : "work.read");
    if (index) {
      expect(inventoryReads).toBe(0);
      await page.getByRole("button", { name: "Select tracked files" }).click();
      await page.getByRole("combobox", { name: "Add a tracked file" }).selectOption({ label: selectedPath });
    }
    await page.getByRole("button", { name: "Preview direction" }).click();
    const directionPreview = page.getByRole("region", { name: "Preview direction" });
    await expect(directionPreview).toContainText(saved.text);
    if (index) {
      await expect(directionPreview).toContainText(selectedPath);
      const digest = directionPreview.getByText(selectedInput.sha256, { exact: true });
      await expect(digest).toBeHidden();
      const disclosure = directionPreview.getByText("Technical details", { exact: true });
      await disclosure.focus();
      await disclosure.press("Enter");
      await expect(digest).toBeVisible();
      await expect(directionPreview).not.toContainText("notes/independent.md");
    }
    expect(offers.size).toBe(index);
    await page.getByRole("button", { name: "Offer this direction" }).click();
    if (index === 1) {
      await expect(page.getByRole("button", { name: "Retry the same offer" })).toBeVisible();
      await page.goto("/?reopen#session=fixture-rotated");
      const recover = page.getByRole("button", { name: "Check pending research issues" });
      await expect(recover).toBeVisible();
      expect(recoveryReads).toBe(0);
      await recover.click();
    }
    const receipt = page.getByRole("status").filter({ hasText: "Research issue recorded" });
    await expect(receipt).toBeVisible();
    const id = [...offers.keys()][index]!;
    await expect(receipt).not.toContainText(id);
    const link = receipt.getByRole("link", { name: "Open " + title });
    const target = "#agent-work/research-issues/offer/" + id;
    await expect(link).toHaveAttribute("href", target);
    if (index === 1) {
      expect(recoveryReads).toBe(1);
      await link.click();
      await expect(page).toHaveURL(new RegExp(target + "$"));
      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
      await expect(page.getByText(offers.get(id)!.direction.question, { exact: true })).toBeVisible();
      await page.getByRole("combobox", { name: "Squad", exact: true }).selectOption(sampleSquad.id);
      await page.getByRole("button", { name: "Preview Squad scope" }).click();
      const squadPreview = page.getByRole("region", { name: "Preview Squad scope" });
      await expect(squadPreview).toContainText(selectedInput.sha256);
      await expect(squadPreview).not.toContainText(unselectedInput.sha256);
      expect(squadPreviews).toEqual([id]);
      saved = { ...saved, text: "A different saved question", revision: crypto.randomUUID() };
      await page.reload();
      await expect(page.getByText(offers.get(id)!.direction.question, { exact: true })).toBeVisible();
      await expect(page.getByText(saved.text, { exact: true })).toHaveCount(0);
    }
  }
  expect(recoveryReads).toBeGreaterThanOrEqual(3);
  await page.goto("/#agent-work/research-issues");
  const recent = page.getByRole("region", { name: "Research issues", exact: true });
  await expect(recent.getByRole("link")).toHaveCount(100);
  await expect(recent.getByRole("link", { name: /Trace the assumption/ })).toHaveCount(0);
  expect(postCount).toBe(2);
  expect(previews).toEqual(directions);
  expect([...offers.values()].map((offer) => offer.direction.title)).toEqual(directions);
  expect(executionRequests).toEqual(["/api/squad-runs/preview"]);
  await page.unrouteAll({ behavior: "wait" });
});
