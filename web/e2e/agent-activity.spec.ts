import { expect, test } from "@playwright/test";
import type { Team } from "../src/api/sections";
import { mockWorkspaceEvents } from "./workspace-events";
import { openDestination } from "./navigation";
import { startOnStatusBoard } from "./claims-display";

const WORKSPACE = "11111111-2222-4333-8444-555555555555";
const CLAIM_ID = "11111111-1111-4111-8111-111111111111";
const CLAIM_TITLE = "自然数加零的对称性";
const EVIDENCE_ID = "77777777-7777-4777-8777-777777777777";

test("running proof jobs agree across Agent activity, Claims, Chats and the Team badge", async ({ page, request }) => {
  await startOnStatusBoard(page);
  await request.post("/__reset", { data: {} });
  const emitEvent = await mockWorkspaceEvents(page, WORKSPACE);
  let finished = false;
  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        workspace_events: { workspace_id: WORKSPACE, cursor: finished ? "2" : "1", coverage: "workspace-writes-v1" },
      },
    });
  });
  await page.route("**/api/team", async (route) => {
    const response = await route.fetch();
    const team = (await response.json()) as Team;
    if (finished) team.jobs = team.jobs.map((job) => (job.id === "j2" ? { ...job, state: "succeeded" } : job));
    await route.fulfill({ response, json: team });
  });

  // The fixture has no Agent work, two jobs for the same proof node, and a proof
  // thread that reports both jobs. The thread keeps its old count after one job finishes.
  await page.goto("/#session=fixture");
  const rail = page.locator("nav.rail");
  const launcher = page.getByRole("button", { name: /^Agent activity/ });
  const team = rail.getByRole("link", { name: /^Team/ });
  await expect(launcher.getByText("2 running", { exact: true })).toBeVisible();
  await expect(team).toHaveAccessibleName(/2 running/);
  await expect(team.locator(".rail-badge")).toHaveText("2");

  await openDestination(page, "Claims");
  const card = page.locator(".board-card").filter({ hasText: CLAIM_TITLE });
  await expect(card.getByText("2 running", { exact: true })).toBeVisible();
  await expect(card.getByRole("link", { name: "1 result to review", exact: true })).toBeVisible();
  // #345: waiting items are counted once, in Needs you, not again in the status bar.
  await expect(page.locator("nav.section-nav .work-waiting")).toContainText(/Needs you · \d/);
  await expect(page.locator(".agent-dock-status")).not.toContainText("to review");

  await rail.getByRole("link", { name: "Chats", exact: true }).click();
  const proof = page.getByRole("region", { name: "Proof activity", exact: true });
  await expect(proof.getByText("2 working", { exact: true })).toBeVisible();
  await launcher.click();
  const activity = page.getByRole("region", { name: "Agent activity", exact: true });
  const running = activity.locator('[data-activity-source="job"][data-activity-state="running"]');
  await expect(running).toHaveCount(2);
  await expect(running.first()).toContainText(CLAIM_TITLE);
  await expect(running.first()).toContainText("GPT-5 Codex");
  await expect(running.first().locator("time")).toContainText(/ago/);
  const runningFilter = activity.getByRole("button", { name: "Running", exact: true });
  await runningFilter.click();
  await expect(runningFilter).toHaveAttribute("aria-pressed", "true");
  await expect(activity.locator("[data-activity-state]")).toHaveCount(2);

  let navigations = 0;
  const countNavigations = () => navigations++;
  page.on("framenavigated", countNavigations);
  finished = true;
  await emitEvent({
    id: "2",
    type: "workspace.changed",
    workspace_id: WORKSPACE,
    schema_version: 1,
    occurred_at: new Date().toISOString(),
    actor: { kind: "system", id: null },
    subject: { kind: "workspace", id: WORKSPACE },
    data: { area: "proof", claim_id: CLAIM_ID },
  });
  await expect(running).toHaveCount(1);
  await expect(launcher.getByText("1 running", { exact: true })).toBeVisible();
  await expect(team).toHaveAccessibleName(/1 running/);
  await expect(team.locator(".rail-badge")).toHaveText("1");
  await expect(proof.getByText("1 working", { exact: true })).toBeVisible();
  expect(navigations).toBe(0);
  page.off("framenavigated", countNavigations);

  await activity.getByRole("button", { name: "Completed", exact: true }).click();
  await expect(activity.locator('[data-activity-source="job"][data-activity-state="completed"]')).toHaveCount(2);

  await openDestination(page, "Claims");
  await expect(card.getByText("1 running", { exact: true })).toBeVisible();
  const reviewFilter = activity.getByRole("button", { name: "Needs review", exact: true });
  await reviewFilter.click();
  await expect(reviewFilter).toHaveAttribute("aria-pressed", "true");
  await expect(activity.locator("[data-activity-state]")).toHaveCount(1);
  const review = activity.getByRole("link", { name: new RegExp(CLAIM_TITLE) });
  await expect(review).toHaveAttribute("href", `#review/${EVIDENCE_ID}`);
  await review.click();
  await expect(page).toHaveURL(new RegExp(`#review/${EVIDENCE_ID}$`));
  await expect(page.getByRole("button", { name: "Open in Project map", exact: true })).toBeVisible();

  await launcher.click();
  await activity.getByRole("button", { name: "Running", exact: true }).click();
  await running.getByRole("button").click();
  const origin = page.locator(".main-proof-graph").getByRole("button", { name: /^Proof obligation 2/ });
  await expect(origin).toHaveAttribute("aria-pressed", "true");
});

test("an empty Agent activity panel offers a path to Agent tasks", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  await page.route("**/api/inbox", (route) => route.fulfill({ json: { items: [] } }));
  await page.route("**/api/team", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), jobs: [] } });
  });
  await page.route("**/api/threads", (route) => route.fulfill({ json: { threads: [] } }));
  await page.goto("/#session=fixture");

  await page.getByRole("button", { name: "Agent activity", exact: true }).press("Enter");
  const activity = page.getByRole("region", { name: "Agent activity", exact: true });
  await expect(activity.getByText("No active work or results to review.", { exact: true })).toBeVisible();
  await expect(activity.getByRole("group", { name: "Filter activity", exact: true })).toHaveCount(0);
  expect((await activity.boundingBox())!.height).toBeLessThan(100);
  const assignment = activity.getByRole("link", { name: "Open Agent tasks", exact: true });
  await expect(assignment).toBeInViewport({ ratio: 1 });
  await assignment.press("Enter");
  await expect(page).toHaveURL(/#agent-work$/);
  await expect(page.getByRole("main").getByRole("heading", { name: "Agent tasks", exact: true })).toBeVisible();
});

test("Agent tasks empty state explains active proof runs and links to Claims and Team Jobs (#269, #282)", async ({
  page,
  request,
}) => {
  await request.post("/__reset", { data: {} });
  await page.goto("/#session=fixture");
  const launcher = page.getByRole("button", { name: /^Agent activity/ });
  await expect(launcher.getByText("2 running", { exact: true })).toBeVisible();
  await expect(launcher.getByText("1 queued", { exact: true })).toBeVisible();

  await launcher.click();
  const activity = page.getByRole("region", { name: "Agent activity", exact: true });
  await activity.getByRole("button", { name: "Running", exact: true }).click();
  await expect(activity.locator("[data-activity-state]")).toHaveCount(2);
  await activity.getByRole("button", { name: "Queued", exact: true }).click();
  await expect(activity.locator("[data-activity-state]")).toHaveCount(1);
  await page.keyboard.press("Escape");

  await openDestination(page, "Agent tasks");
  const main = page.getByRole("main");
  await expect(main.getByText("No Agent tasks in this project yet.", { exact: true })).toBeVisible();
  await expect(
    main.getByText("Active proof runs (2 running, 1 queued) are listed separately under Claims and Team → Jobs."),
  ).toBeVisible();
  await expect(main.getByRole("link", { name: "Open Claims", exact: true })).toHaveAttribute("href", "#claims");
  await main.getByRole("link", { name: "Open Team → Jobs", exact: true }).click();
  await expect(page).toHaveURL(/#team\/jobs$/);
  await expect(main.getByRole("table").getByText("Running", { exact: true })).toHaveCount(2);
});

test("Agent activity filter chips stay on one row at 1440 and 860 px (#327)", async ({ page, request }) => {
  await request.post("/__reset", { data: {} });
  for (const viewport of [
    { width: 1440, height: 900 },
    { width: 860, height: 720 },
  ]) {
    await page.setViewportSize(viewport);
    await page.goto("/#session=fixture");
    await page.getByRole("button", { name: /^Agent activity/ }).click();
    const filters = page.getByRole("region", { name: "Agent activity", exact: true }).getByRole("group", {
      name: "Filter activity",
      exact: true,
    });
    const buttons = filters.getByRole("button");
    await expect(buttons).toHaveCount(6);
    const tops = await buttons.evaluateAll((elements) =>
      elements.map((el) => Math.round(el.getBoundingClientRect().top)),
    );
    expect(new Set(tops).size).toBe(1);
    const overflow = await filters.evaluate((el) => el.scrollWidth - el.clientWidth);
    expect(overflow).toBeLessThanOrEqual(1);
    await page.keyboard.press("Escape");
  }
});

test("Agent activity groups consecutive running jobs for the same claim (#327)", async ({ page, request }) => {
  await request.post("/__reset", { data: {} });
  await page.goto("/#session=fixture");
  await page.getByRole("button", { name: /^Agent activity/ }).click();
  const activity = page.getByRole("region", { name: "Agent activity", exact: true });
  await activity.getByRole("button", { name: "Running", exact: true }).click();
  const rows = activity.locator('[data-activity-source="job"][data-activity-state="running"]');
  await expect(rows).toHaveCount(2);
  await expect(rows.nth(0).locator("strong")).toHaveText(CLAIM_TITLE);
  await expect(rows.nth(1)).toHaveAttribute("data-grouped-claim", "true");
  await expect(rows.nth(1).locator("strong")).not.toHaveText(CLAIM_TITLE);
});

test("full Activity page supports durable triage, keyboard E/H/Z, source filters, and bulk actions (#249)", async ({
  page,
  request,
}) => {
  await request.post("/__reset", { data: {} });
  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        workspace_events: { workspace_id: WORKSPACE, cursor: "1", coverage: "workspace-writes-v1" },
      },
    });
  });
  await page.goto("/#session=fixture");
  await page.evaluate(() => window.localStorage.clear());
  await page.goto("/#agent-work/activity");

  const main = page.getByRole("main");
  const triage = main.locator('.agent-dock-activity[data-triage="true"]');
  await expect(triage).toBeVisible();
  const activeRows = triage.locator("li[data-activity-id]");
  const initialCount = await activeRows.count();
  expect(initialCount).toBeGreaterThanOrEqual(3);

  // Source filter narrows to Proof jobs only.
  await triage.getByRole("button", { name: "Proof jobs", exact: true }).click();
  await expect(triage.locator('li[data-activity-source="job"]')).toHaveCount(await activeRows.count());
  await triage.getByRole("button", { name: "All sources", exact: true }).click();
  await expect(activeRows).toHaveCount(initialCount);

  // Keyboard E archives the first row; Z undoes it.
  const firstId = await activeRows.first().getAttribute("data-activity-id");
  expect(firstId).toBeTruthy();
  await page.keyboard.press("e");
  await expect(triage.locator(`li[data-activity-id="${firstId}"]`)).toHaveCount(0);
  await expect(triage.getByRole("status")).toContainText("Item archived.");
  await page.keyboard.press("z");
  await expect(triage.locator(`li[data-activity-id="${firstId}"]`)).toHaveCount(1);

  // Archive again via button, reload, and verify persistence scoped to workspace ID.
  await triage
    .locator(`li[data-activity-id="${firstId}"]`)
    .getByRole("button", { name: "Archive", exact: true })
    .click();
  await expect(triage.locator(`li[data-activity-id="${firstId}"]`)).toHaveCount(0);
  const storedKeys = await page.evaluate(() => Object.keys(window.localStorage));
  expect(storedKeys).toContain(`trellin.activity.triage.v1.${WORKSPACE}`);

  await page.reload();
  const reloadedTriage = page.getByRole("main").locator('.agent-dock-activity[data-triage="true"]');
  await expect(reloadedTriage).toBeVisible();
  await expect(reloadedTriage.locator(`li[data-activity-id="${firstId}"]`)).toHaveCount(0);
  await reloadedTriage.getByRole("tab", { name: /^Archived/ }).click();
  await expect(reloadedTriage.locator(`li[data-activity-id="${firstId}"]`)).toHaveCount(1);

  // Bulk actions: restore first row, mark all read, then archive read.
  await reloadedTriage
    .locator(`li[data-activity-id="${firstId}"]`)
    .getByRole("button", { name: "Restore", exact: true })
    .click();
  await reloadedTriage.getByRole("tab", { name: /^Active/ }).click();
  await reloadedTriage.getByRole("button", { name: "Bulk actions", exact: true }).click();
  await page.getByRole("menuitem", { name: "Mark all read", exact: true }).click();
  await expect(reloadedTriage.getByRole("tab", { name: /^Unread \(0\)/ })).toBeVisible();

  await reloadedTriage.getByRole("button", { name: "Bulk actions", exact: true }).click();
  await page.getByRole("menuitem", { name: "Archive read", exact: true }).click();
  await expect(reloadedTriage.getByRole("tab", { name: /^Active \(0\)/ })).toBeVisible();
  await expect(reloadedTriage.getByText("No active items.", { exact: true })).toBeVisible();
});

test("snoozed activity row wakes early when its state changes (#249)", async ({ page, request }) => {
  await request.post("/__reset", { data: {} });
  const emitEvent = await mockWorkspaceEvents(page, WORKSPACE);
  let finished = false;
  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        workspace_events: { workspace_id: WORKSPACE, cursor: finished ? "2" : "1", coverage: "workspace-writes-v1" },
      },
    });
  });
  await page.route("**/api/team", async (route) => {
    const response = await route.fetch();
    const team = (await response.json()) as Team;
    if (finished) team.jobs = team.jobs.map((job) => (job.id === "j2" ? { ...job, state: "succeeded" } : job));
    await route.fulfill({ response, json: team });
  });

  await page.goto("/#session=fixture");
  await page.evaluate(() => window.localStorage.clear());
  await page.goto("/#agent-work/activity");

  const triage = page.getByRole("main").locator('.agent-dock-activity[data-triage="true"]');
  const j2Row = triage.locator('li[data-activity-id="job:j2"]');
  await expect(j2Row).toHaveAttribute("data-activity-state", "running");

  // Hover j2 to make it the active shortcut target and press H to snooze for 1h.
  await j2Row.hover();
  await page.keyboard.press("h");
  await expect(j2Row).toHaveCount(0);
  await triage.getByRole("tab", { name: /^Snoozed \(1\)/ }).click();
  await expect(triage.locator('li[data-activity-id="job:j2"]')).toBeVisible();

  // State change (running -> succeeded) wakes j2 early into Active.
  finished = true;
  await emitEvent({
    id: "2",
    type: "workspace.changed",
    workspace_id: WORKSPACE,
    schema_version: 1,
    occurred_at: new Date().toISOString(),
    actor: { kind: "system", id: null },
    subject: { kind: "workspace", id: WORKSPACE },
    data: { area: "proof", claim_id: CLAIM_ID },
  });

  await expect(triage.getByRole("tab", { name: /^Snoozed \(0\)/ })).toBeVisible();
  await triage.getByRole("tab", { name: /^Active/ }).click();
  await expect(triage.locator('li[data-activity-id="job:j2"]')).toHaveAttribute("data-activity-state", "completed");
});
