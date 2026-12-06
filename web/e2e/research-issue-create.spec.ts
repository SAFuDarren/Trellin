import { expect, test } from "@playwright/test";
import type { ResearchDirection, ResearchOffer } from "../src/api/squadRuns";
import { openDestination } from "./navigation";
import { FIXTURE_CLAIM_TITLE } from "./project-map";
import { workspace } from "./squad-run-fixture";

const PATH = `/api/v1/workspaces/${workspace}/research-issues`;
const FIRST_CLAIM = { id: "11111111-1111-4111-8111-111111111111", title: FIXTURE_CLAIM_TITLE };
const SECOND_CLAIM = { id: "aaaaaaaa-0000-4000-8000-000000000001", title: FIXTURE_CLAIM_TITLE };

test("Work creates and reopens independent research issues for exact claims and the project", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  const issues = new Map<string, ResearchOffer>();
  const submissions: { id: string; direction: ResearchDirection }[] = [];
  const previews: ResearchDirection[] = [];
  const execution: string[] = [];

  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: { ...(await response.json()), review_identity: { workspace_id: workspace } },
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
  await page.route("**/api/squad-runs?offer=*", (route) => route.fulfill({ json: { available: true, runs: [] } }));
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && ![PATH, PATH + "/preview"].includes(path)) execution.push(path);
  });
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
    // Both scenarios commit the issue before the response is lost.
    if ([1, 3].includes(submissions.length)) return route.abort("connectionreset");
    return route.fulfill({ status: 201, json: { issue } });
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
      await page.getByRole("button", { name: "Check pending Work offers" }).press("Enter");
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
});
