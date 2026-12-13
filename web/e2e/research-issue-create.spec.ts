import { expect, test, type Page } from "@playwright/test";
import type {
  ResearchDirection,
  ResearchOffer,
  SquadRun,
  SquadRunPreview,
  SquadRunRequest,
} from "../src/api/squadRuns";
import { openDestination } from "./navigation";
import { FIXTURE_CLAIM_TITLE } from "./project-map";
import {
  completedFixture,
  executed,
  executionDigest,
  executionTask,
  mockResearchOffers,
  previewFixture,
  returned,
  runFixture,
  workspace,
} from "./squad-run-fixture";
import { mockSquadReads, sampleSquad } from "./squad-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

const PATH = `/api/v1/workspaces/${workspace}/research-issues`;
const FIRST_CLAIM = { id: "11111111-1111-4111-8111-111111111111", title: FIXTURE_CLAIM_TITLE };
const SECOND_CLAIM = { id: "aaaaaaaa-0000-4000-8000-000000000001", title: FIXTURE_CLAIM_TITLE };

async function mockIssueCreation(page: Page, lostReplies: number[] = []) {
  const issues = new Map<string, ResearchOffer>();
  const submissions: { id: string; direction: ResearchDirection }[] = [];
  const previews: ResearchDirection[] = [];
  function inline(direction: ResearchDirection): ResearchDirection {
    expect(direction).not.toHaveProperty("proof_note");
    expect(direction.required_capabilities).toEqual(["work.read"]);
    expect(direction.deliverable).not.toHaveLength(0);
    expect(direction.acceptance_criteria).not.toHaveLength(0);
    return { ...direction, claim_id: direction.claim_id ?? null, proof_note: null };
  }
  await page.route("**" + PATH + "/preview", (route) => {
    const draft = inline(route.request().postDataJSON());
    previews.push(draft);
    return route.fulfill({ json: { draft } });
  });
  await page.route("**" + PATH + "/*", (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const id = new URL(route.request().url()).pathname.split("/").at(-1)!;

    const issue = issues.get(id);
    if (!issue) return route.fulfill({ status: 404, json: { error: { code: "research_issue.not_found" } } });
    return route.fulfill({ json: { issue } });
  });
  await page.route("**" + PATH, (route) => {
    const request = route.request();
    if (request.method() === "GET") {
      return route.fulfill({ json: { items: [...issues.values()].reverse(), next_cursor: null } });
    }
    const id = request.headers()["idempotency-key"]!;
    expect(id).toMatch(/^[0-9a-f-]{36}$/);
    const body = request.postDataJSON();
    const direction = inline(body.direction);
    expect(body).not.toHaveProperty("inputs");
    submissions.push({ id, direction });
    if (issues.has(id)) expect(issues.get(id)!.direction).toEqual(direction);
    const issue: ResearchOffer = {
      id,
      direction,
      inputs: [],
      input_status: "ready",
      created_at: "2026-08-04T12:00:00Z",
    };
    issues.set(id, issue);
    // Simulate a lost reply after committing the issue.
    if (lostReplies.includes(submissions.length)) return route.abort("connectionreset");
    return route.fulfill({ status: 201, json: { issue } });
  });
  return { issues, submissions, previews };
}

test("Work creates and reopens independent research issues for exact claims and the project", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  const { issues, submissions, previews } = await mockIssueCreation(page, [1, 3]);
  const execution: string[] = [];
  let current: SquadRun | undefined;
  let prepared: SquadRunPreview | undefined;
  await mockSquadReads(page, () => [sampleSquad]);
  const emit = await mockWorkspaceEvents(page, workspace);

  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        review_identity: { workspace_id: workspace },
        workspace_events: { workspace_id: workspace, cursor: "0", coverage: "workspace-writes-v1" },
      },
    });
  });
  await page.route("**/api/project-canvas/claims", async (route) => {
    const response = await route.fetch();
    const { claims } = await response.json();
    await route.fulfill({
      response,
      json: {
        claims: claims.map((claim: { id: string; title: string }) =>
          claim.id === SECOND_CLAIM.id ? { ...claim, title: SECOND_CLAIM.title } : claim,
        ),
      },
    });
  });
  await page.route("**/api/squad-runs", (route) =>
    route.fulfill({ json: { available: true, runs: current ? [current] : [] } }),
  );
  await page.route("**/api/squad-runs?offer=*", (route) => {
    const offer = new URL(route.request().url()).searchParams.get("offer");
    return route.fulfill({ json: { available: true, runs: current?.offer_id === offer ? [current] : [] } });
  });
  await page.route("**/api/squad-runs?run=*", (route) => route.fulfill({ json: { run: current } }));
  await page.route("**/api/squad-runs/preview", (route) => {
    const request = route.request().postDataJSON() as SquadRunRequest;
    const issue = issues.get(request.offer_id)!;
    const preview = previewFixture(request, false, false);
    prepared = {
      ...preview,
      plan: { ...preview.plan, offer: { ...preview.plan.offer, id: issue.id, inputs: [] } },
      outgoing: { ...preview.outgoing, direction: issue.direction, input_pins: [] },
    };
    return route.fulfill({ json: prepared });
  });
  await page.route("**/api/squad-runs/approve", (route) => {
    current = runFixture(prepared!);
    return route.fulfill({ json: { run: current } });
  });
  await page.route("**/api/agent-work?task=" + executionTask, (route) =>
    route.fulfill({
      json: {
        task: {
          id: executionTask,
          status: "delivered",
          delivery_sha256: executionDigest,
          delivery: { summary: "Exact execution receipt", body: "The original synthetic delivery.", checks: [] },
        },
      },
    }),
  );
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && ![PATH, PATH + "/preview"].includes(path)) execution.push(path);
  });
  await page.goto("/#session=fixture");
  await openDestination(page, "Research issues");
  const create = page.getByRole("link", { name: "New research issue", exact: true });
  await expect(create).toBeVisible();
  const scenarios = [
    { title: "Check the fixed assumption", claim: FIRST_CLAIM },
    { title: "Compare the alternate argument", claim: FIRST_CLAIM },
    { title: "Read the composition case", claim: SECOND_CLAIM },
    { title: "Collect open project questions", claim: null },
  ];
  for (const [index, { title, claim }] of scenarios.entries()) {
    await create.focus();
    await page.keyboard.press("Enter");
    const form = page.getByRole("form", { name: "New research issue" });
    const question = `Which evidence supports direction ${index + 1}?`;
    await expect(form.getByLabel("Issue title")).toBeFocused();
    await form.getByLabel("Issue title").fill(title);
    await form.getByLabel("Research question").fill(question);
    const label = claim ? claim.title + " · " + claim.id.slice(-8) : "Project issue";
    if (claim) {
      await form.getByRole("button", { name: "Link a claim" }).press("Enter");
      const search = page.getByRole("combobox", { name: "Search claims" });
      await search.fill(label);
      await expect(page.getByRole("option", { name: label, exact: true })).toBeVisible();
      await search.press("Enter");
    }
    await form.getByRole("button", { name: "Preview direction", exact: true }).focus();
    await page.keyboard.press("Enter");
    const preview = form.getByRole("region", { name: "Preview direction" });
    await expect(preview).toBeFocused();
    await expect(preview.getByText(question)).toBeVisible();
    await expect(preview.getByText(label, { exact: true })).toBeVisible();
    expect(previews[index]?.claim_id).toBe(claim?.id ?? null);
    expect(issues.size).toBe(index);
    await page.keyboard.press("Tab");
    await expect(form.getByRole("button", { name: "Save research issue" })).toBeFocused();
    await page.keyboard.press("Enter");
    if (index === 0) {
      await form.getByRole("button", { name: "Retry the same offer" }).press("Enter");
      expect(submissions[0]).toEqual(submissions[1]);
    } else if (index === 1) {
      await expect(form.getByRole("button", { name: "Retry the same offer" })).toBeVisible();
      await page.reload();
      await page.getByRole("button", { name: "Check pending research issues" }).press("Enter");
      await page.getByRole("link", { name: `Open ${title}`, exact: true }).press("Enter");
    }
    await expect(page.getByRole("heading", { name: title })).toBeVisible();
    await expect(page.getByText(question, { exact: true })).toBeVisible();
    await expect(page).toHaveURL(/#agent-work\/research-issues\/offer\/[0-9a-f-]{36}$/);
    const locate = page.getByRole("button", { name: "Locate claim on project map" });
    if (claim) {
      await locate.press("Enter");
      await expect(page.locator(`.project-canvas-node[data-claim-id="${claim.id}"]`)).toHaveAttribute(
        "aria-pressed",
        "true",
      );
      await expect(page.locator(".proof-return")).toHaveCount(0);
      if (index === 0) {
        const inspector = page.locator(".inspector-disclosure").filter({
          has: page.getByText("Research issues", { exact: true }),
        });
        await inspector.getByText("Research issues", { exact: true }).press("Enter");
        await expect(inspector.getByRole("link", { name: title, exact: true })).toHaveAttribute(
          "href",
          `#agent-work/research-issues/offer/${[...issues.keys()][0]}`,
        );
        await inspector.getByRole("link", { name: "New research issue" }).press("Enter");
        const claimForm = page.getByRole("form", { name: "New research issue" });
        await expect(claimForm.getByRole("button", { name: "Link a claim" })).toContainText(label);
        await claimForm.getByRole("button", { name: "Cancel", exact: true }).press("Enter");
      }
      await openDestination(page, "Research issues");
    } else {
      await expect(locate).toHaveCount(0);
    }
  }
  expect(submissions).toHaveLength(scenarios.length + 1);
  expect(issues.size).toBe(scenarios.length);
  await page.reload();
  await openDestination(page, "Research issues");
  for (const { id, direction } of issues.values()) {
    await expect(page.getByRole("link", { name: new RegExp(direction.title) })).toHaveAttribute(
      "href",
      `#agent-work/research-issues/offer/${id}`,
    );
  }
  expect(execution).toEqual([]);
  const board = page.getByRole("region", { name: "Research issues", exact: true });
  const first = [...issues.values()][0]!;
  const title = first.direction.title;
  const card = board.getByRole("link", { name: new RegExp(title) });
  const claim = page.getByRole("button", { name: "Claim", exact: true });
  await claim.press("Enter");
  const filter = page.getByRole("combobox", { name: "Find a filter" });
  await filter.fill(FIXTURE_CLAIM_TITLE + " · " + FIRST_CLAIM.id.slice(-8).toUpperCase());
  await filter.press("Enter");
  await expect(board.getByRole("link")).toHaveCount(2);
  await page.getByRole("button", { name: "Agent chat", exact: true }).press("Enter");
  await page.getByRole("button", { name: "Collapse Agent panel" }).press("Enter");
  await expect(board.getByRole("link")).toHaveCount(2);
  await card.press("Enter");
  await page.getByText("Properties", { exact: true }).press("Enter");
  await expect(page.getByText("Unassigned", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "All research issues" }).press("Enter");
  await expect(board.getByRole("link")).toHaveCount(2);
  await expect(card).toBeFocused();

  await card.press("Enter");
  await page.getByRole("combobox", { name: "Squad", exact: true }).selectOption(sampleSquad.id);
  await page.getByRole("button", { name: "Preview Squad scope" }).press("Enter");
  await page.getByRole("button", { name: "Authorize Squad run" }).press("Enter");
  await expect(page.getByRole("region", { name: "Run progress" })).toBeVisible();

  async function advance(id: string, run: SquadRun) {
    current = run;
    await emit({
      id,
      type: "squad.changed",
      schema_version: 1,
      workspace_id: workspace,
      occurred_at: "2026-01-09T09:00:10Z",
      actor: { kind: "system", id: null },
      subject: { kind: "research_issue", id: first.id },
      data: { run_id: run.id, stage: run.stage, state: run.state, outcome: run.outcome },
    });
  }

  await advance("1", runFixture(prepared!, { stage: "rework", steps: [executed, returned] }));
  await expect(page.getByText("Returned for rework", { exact: true })).toBeVisible();
  await advance("2", completedFixture(prepared!));
  await expect(page.getByRole("heading", { name: "Final report" })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Review of rework · Review Agent/ })).toBeVisible();
  await page.getByRole("button", { name: "View Execution delivery" }).press("Enter");
  await expect(page.getByRole("heading", { name: "Exact execution receipt" })).toBeVisible();

  await page.getByRole("link", { name: "Back to issue" }).press("Enter");
  await expect(page.getByRole("heading", { name: title })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Final report" })).toBeVisible();
  expect(current?.offer_id).toBe(first.id);
  expect(execution).toEqual(["/api/squad-runs/preview", "/api/squad-runs/approve"]);
});

test.describe("Converting a map idea to a research issue", () => {
  const ideas = "/api/project-canvas/ideas";

  test.beforeEach(async ({ request }) => {
    await request.post("/__reset", { data: {} });
  });
  test.afterEach(async ({ request }) => {
    await request.post("/__reset", { data: {} });
  });

  test("conversion waits for the current workspace identity", async ({ page, request }) => {
    await request.post(ideas, { data: { action: "create", title: "First question" } });
    await mockResearchOffers(page);
    let release!: () => void;
    const pending = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route("**/api/inbox", async (route) => {
      await pending;
      await route.fallback();
    });
    await page.goto("/#session=fixture");
    await page.getByRole("button", { name: /First question/ }).click();
    const convert = page.getByRole("link", { name: "Turn into research issue" });
    try {
      await expect(convert).toBeDisabled();
    } finally {
      release();
    }
    await expect(convert).toBeEnabled();
    await convert.press("Enter");
    await expect(page.getByRole("form", { name: "New research issue" })).toBeVisible();
  });

  for (const scenario of ["cancel", "navigate away", "save", "retry linking"] as const) {
    test(`${scenario} keeps the association scoped to one draft`, async ({ page, request }) => {
      const abandoned = scenario === "cancel" || scenario === "navigate away";
      const retry = scenario === "retry linking";
      // An unanchored idea shares its destination with the ordinary New research issue link.
      const anchor = scenario === "navigate away" ? null : FIRST_CLAIM.id;
      const response = await request.post(ideas, {
        data: { action: "create", title: "Compare two methods", relation: "note", anchor_claim_id: anchor },
      });
      const { idea } = await response.json();
      await mockResearchOffers(page);
      const { submissions } = await mockIssueCreation(page);
      const links: unknown[] = [];
      await page.route("**" + ideas, (route) => {
        const req = route.request();
        if (req.method() === "POST" && req.postDataJSON().action === "link-offer") {
          links.push(req.postDataJSON());
          if (retry && links.length === 1) return route.fulfill({ status: 503, json: {} });
        }
        return route.continue();
      });

      await page.goto("/#session=fixture");
      await page.getByRole("button", { name: /Compare two methods/ }).click();
      await page.getByRole("link", { name: "Turn into research issue" }).click();
      const form = page.getByRole("form", { name: "New research issue" });
      await expect(form).toBeVisible();
      if (scenario === "cancel") {
        await form.getByRole("button", { name: "Cancel", exact: true }).click();
      } else if (scenario === "navigate away") {
        await openDestination(page, "Project map");
        await openDestination(page, "Research issues");
      }
      if (abandoned) await page.getByRole("link", { name: "New research issue", exact: true }).click();

      const title = abandoned ? "An independent question" : "Compare the proposed methods";
      await form.getByLabel("Issue title").fill(title);
      await form.getByLabel("Research question").fill("What does the example establish?");
      await form.getByRole("button", { name: "Preview direction", exact: true }).click();
      await form.getByRole("button", { name: "Save research issue" }).click();
      if (retry) {
        const retryLink = page.getByRole("button", { name: "Retry linking idea" });
        await expect(retryLink).toBeVisible();
        expect(submissions).toHaveLength(1);
        await retryLink.click();
      }

      await expect(page.getByRole("heading", { name: title, exact: true })).toBeVisible();
      expect(submissions).toHaveLength(1);
      const { id, direction } = submissions[0]!;
      expect(direction.claim_id).toBe(abandoned ? null : anchor);
      const link = { action: "link-offer", id: idea.id, offer_id: id };
      expect(links).toEqual(abandoned ? [] : retry ? [link, link] : [link]);
      const saved = await (await request.get(ideas)).json();
      expect(saved.ideas).toEqual([expect.objectContaining({ id: idea.id, linked_offer_ids: abandoned ? [] : [id] })]);
      if (!abandoned) {
        const related = page.getByRole("region", { name: "Linked ideas" });
        await related.getByRole("link", { name: "Compare two methods" }).press("Enter");
        const editor = page.getByRole("dialog", { name: "Edit research idea" });
        await expect(editor.getByLabel("Idea title")).toHaveValue("Compare two methods");
        await expect(editor.getByRole("link", { name: id.slice(-8).toUpperCase() })).toHaveAttribute(
          "href",
          "#agent-work/research-issues/offer/" + id,
        );
        expect(submissions).toHaveLength(1);
      }
    });
  }
});
