// SPDX-License-Identifier: Apache-2.0
import { expect, test, type Locator } from "@playwright/test";
import type { AgentWorkTask } from "../src/api/agentWork";
import { openDestination, railSpace } from "./navigation";

async function mark(scope: Locator, kind: string, value: string) {
  const icon = scope.locator(`svg[data-status-kind="${kind}"][data-status="${value}"]`);
  await expect(icon).toBeVisible();
  await expect(icon).toHaveAttribute("aria-hidden", "true");
  return icon.evaluate((svg) => ({ glyph: svg.getAttribute("data-glyph"), stroke: getComputedStyle(svg).stroke }));
}

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test("only an actionable delivery shares the Needs you mark across task layouts and activity", async ({ page }) => {
  const delivery: AgentWorkTask = {
    id: "11000000-0000-4000-8000-000000000271",
    title: "Review this draft",
    agent_name: "Writer",
    mode: "draft",
    status: "delivered",
    created_at: "2026-11-25T10:00:00Z",
    updated_at: "2026-11-25T10:05:00Z",
    delivery_sha256: "a".repeat(64),
    predecessor_id: null,
    error: null,
    delivery: { kind: "report", summary: "Draft is ready.", body: "Synthetic draft.", checks: [] },
  };
  const archived = {
    ...delivery,
    id: "11000000-0000-4000-8000-000000000272",
    title: "Archived draft",
    archived_workspace_id: "11000000-0000-4000-8000-000000000273",
  };
  await page.route("**/api/agent-work", (route) =>
    route.fulfill({ json: { available: true, tasks: [delivery, archived] } }),
  );
  await page.route("**/api/agent-work?task=" + delivery.id, (route) => route.fulfill({ json: { task: delivery } }));
  await page.goto("/#session=fixture");
  await openDestination(page, "Agent tasks");

  const waiting = page.locator(".work-waiting");
  await expect(waiting.getByText(archived.title)).toHaveCount(0);
  await expect(waiting.getByRole("img", { name: "Result to approve" })).toBeVisible();
  const review = await mark(waiting.getByRole("button", { name: /Review this draft/ }), "waiting", "delivery");
  const list = page.getByRole("list", { name: "All tasks" });
  await expect(list.getByText("Awaiting review")).toBeVisible();
  await expect(list.getByText("Delivery recorded")).toBeVisible();
  expect(await mark(list, "task", "delivered")).toEqual(review);
  const recorded = await mark(list, "task", "deliveryRecorded");
  expect(recorded.glyph).not.toBe(review.glyph);

  for (const layout of ["Board", "Table"]) {
    await page.getByRole("button", { name: "Display", exact: true }).click();
    await page.getByRole("menuitemradio", { name: layout, exact: true }).click();
    const view =
      layout === "Board" ? page.locator(".work-display-board") : page.getByRole("table", { name: "All tasks" });
    expect(await mark(view, "task", "delivered")).toEqual(review);
    expect(await mark(view, "task", "deliveryRecorded")).toEqual(recorded);
  }
  await page.getByRole("link", { name: delivery.title }).click();
  expect(await mark(page.locator(".agent-work-heading"), "task", "delivered")).toEqual(review);
  await page.getByRole("button", { name: /^Agent activity/ }).click();
  const activity = page.getByRole("region", { name: "Agent activity" });
  expect(await mark(activity.locator('[data-activity-state="review"]'), "task", "delivered")).toEqual(review);
  expect(await mark(activity.locator('[data-activity-state="completed"]'), "task", "deliveryRecorded")).toEqual(
    recorded,
  );
});

test("Team and activity agree on running jobs while an enabled rule stays distinct", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "dark" });
  await page.goto("/#session=fixture");
  await railSpace(page, "Team").click();
  await page.locator(".section-nav").getByRole("link", { name: /^Jobs/ }).click();
  const job = page.locator(".team-job-state").filter({ hasText: "Running" }).first();
  const running = await mark(job, "job", "running");
  const launcher = page.getByRole("button", { name: /^Agent activity/ });
  await launcher.click();
  const activity = page.locator('[data-activity-source="job"][data-activity-state="running"]').first();
  expect(await mark(activity, "job", "running")).toEqual(running);
  await launcher.click();
  await railSpace(page, "Automation").click();
  const rule = page.locator(".policy-card header").filter({ hasText: "Enabled" });
  expect((await mark(rule, "automation", "active")).glyph).not.toBe(running.glyph);
});
