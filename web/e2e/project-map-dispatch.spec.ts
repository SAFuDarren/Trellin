import { expect, test } from "@playwright/test";
import { mockWorkspaceEvents } from "./workspace-events";

const WORKSPACE = "11111111-2222-4333-8444-555555555555";
const CLAIM_ID = "11111111-1111-4111-8111-111111111111";

function dispatchPayload(extraUnlocked = 0) {
  const events = [
    {
      seq: 1,
      event_type: "route.refuted",
      route_key: "route-direct",
      receipt_id: "rcpt-refute-1",
      reason: "counterexample verified",
    },
    {
      seq: 2,
      event_type: "task.verified",
      route_key: "route-lemma",
      task_id: "task-lemma",
      receipt_id: "rcpt-lemma-1",
    },
    { seq: 3, event_type: "task.unlocked", route_key: "route-lemma", task_id: "task-a" },
    { seq: 4, event_type: "task.unlocked", route_key: "route-lemma", task_id: "task-b" },
  ];
  const unlocked_counts: Record<string, number> = { "task-a": 1, "task-b": 1 };
  if (extraUnlocked > 0) {
    events.push({ seq: 5, event_type: "task.unlocked", route_key: "route-lemma", task_id: "task-c" });
    unlocked_counts["task-c"] = 1;
  }
  return {
    available: true,
    runs: [
      {
        run: { id: "run-365", claim_id: CLAIM_ID, status: "active", created_at: "2026-12-26T00:00:00Z" },
        routes: [
          {
            route_key: "route-direct",
            title: "Direct attack",
            status: "refuted",
            status_reason: "counterexample verified",
            refutation_receipt_id: "rcpt-refute-1",
            refutation_target: "goal",
          },
          { route_key: "route-lemma", title: "Intermediate lemma", status: "active" },
        ],
        tasks: [
          {
            id: "task-lemma",
            route_key: "route-lemma",
            goal_summary: "Prove key lemma",
            status: "verified",
            attempts: [
              { generation: 1, agent_name: "Prover A", outcome: "recoverable_runtime_failure" },
              {
                generation: 2,
                agent_name: "Prover B",
                outcome: "delivery_ready_for_verification",
                receipt_id: "rcpt-lemma-1",
              },
            ],
          },
          { id: "task-a", route_key: "route-lemma", goal_summary: "Use lemma step A", status: "ready", attempts: [] },
          { id: "task-b", route_key: "route-lemma", goal_summary: "Use lemma step B", status: "ready", attempts: [] },
        ],
        shared_results: [{ id: "shared-1", summary: "Key lemma", receipt_id: "rcpt-lemma-1", retracted: false }],
        events,
        tried_routes_ledger: {
          tried_routes: [],
          reusable_results: [{ id: "shared-1", summary: "Key lemma", receipt_id: "rcpt-lemma-1", retracted: false }],
          counts: { tried_routes: 1, reusable_results: 1 },
        },
        replayed: {
          open_blockers: [],
          open_blocker_count: 1,
          resolved_blocker_count: 0,
          verified_task_ids: ["task-lemma"],
          unlocked_counts,
          refuted_routes: {
            "route-direct": {
              route_key: "route-direct",
              receipt_id: "rcpt-refute-1",
              reason: "counterexample verified",
            },
          },
          needs_recheck_task_ids: [],
          unknown_outcome_task_ids: [],
          event_count: events.length,
        },
      },
    ],
  };
}

test("Project map shows #365 refuted routes, unlocked tasks, attempts history, and preserves camera on live updates (#366)", async ({
  page,
}) => {
  const emitEvent = await mockWorkspaceEvents(page, WORKSPACE);
  let extraUnlocked = 0;
  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        workspace_events: {
          workspace_id: WORKSPACE,
          cursor: extraUnlocked ? "2" : "1",
          coverage: "workspace-writes-v1",
        },
      },
    });
  });
  await page.route("**/api/project-canvas/dispatch", (route) =>
    route.fulfill({ json: dispatchPayload(extraUnlocked) }),
  );

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/#session=fixture");

  const marker = page.locator(`[data-dispatch-claim="${CLAIM_ID}"]`);
  await expect(marker).toContainText("1 refuted · 2 unlocked");

  // Record plot transform before opening and receiving a live event.
  const plot = page.locator(".project-canvas-plot");
  const transformBefore = await plot.evaluate((el) => el.style.transform);

  const toggle = page.getByRole("button", { name: "Routes (1)", exact: true });
  await toggle.click();
  const panel = page.getByRole("region", { name: "Research routes", exact: true });
  await expect(panel).toBeVisible();
  await expect(panel.getByText("1 refuted", { exact: true })).toBeVisible();
  await expect(panel.getByText("2 unlocked", { exact: true })).toBeVisible();
  await expect(panel.getByText("Receipt rcpt-refute-1").first()).toBeVisible();

  // In-place route expansion retains two separate attempts on the same task.
  await panel.locator('details[data-route-key="route-lemma"] > summary').click();
  await expect(panel.getByText("Attempt 1", { exact: true })).toBeVisible();
  await expect(panel.getByText("Attempt 2", { exact: true })).toBeVisible();

  // Arriving live event updates unlocked count without moving the canvas camera.
  extraUnlocked = 1;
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
  await expect(marker).toContainText("1 refuted · 3 unlocked");
  expect(await plot.evaluate((el) => el.style.transform)).toBe(transformBefore);

  // Escape closes the panel and restores focus to the toggle button.
  await panel.getByRole("button", { name: "Close", exact: true }).focus();
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();
  await expect(toggle).toBeFocused();
});

test("Project map dispatch panel stays readable at 640×460 dark (#366)", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.setViewportSize({ width: 640, height: 460 });
  await page.route("**/api/project-canvas/dispatch", (route) => route.fulfill({ json: dispatchPayload(0) }));
  await page.goto("/#session=fixture");
  await page.getByRole("button", { name: "Routes (1)", exact: true }).click();
  const panel = page.getByRole("region", { name: "Research routes", exact: true });
  await expect(panel).toBeVisible();
  const box = (await panel.boundingBox())!;
  expect(box.x).toBeGreaterThanOrEqual(0);
  expect(box.x + box.width).toBeLessThanOrEqual(640);
});
