// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";
import { railSpace } from "./navigation";

const WORKSPACE_ID = "45300000-0000-4000-8000-000000000099";

const ITEMS = [
  {
    id: "execution:att-100",
    source_id: "att-100",
    kind: "execution",
    state: "active",
    member: { user_id: "u-alice", email: "alice@example.org", display_name: "Alice" },
    agent: { runtime_id: "rt-1", label: "Alice Lean Mac", capabilities: { lean: "4.19.0" } },
    work_item: { id: "wi-1", title: "Verify monotonicity lemma", status: "done", spec_sha256: "a".repeat(64) },
    claim: { id: "cl-1", title: "Monotonicity theorem", status: "open", contract_sha256: "b".repeat(64) },
    audience: "workspace",
    occurred_at: "2026-08-12T09:00:00Z",
    summary: "Completed monotonicity Lean proof attempt",
    repeat_count: 1,
    retry_count: 1,
    imported: false,
    version: {
      attempt_id: "att-100",
      task_id: "task-100",
      lease_generation: 2,
      input_sha256: "1".repeat(64),
      result_sha256: "2".repeat(64),
      attachment_id: "file-100",
      receipt_sha256: "3".repeat(64),
      evidence_sha256: null,
      review_id: null,
      import_id: null,
      manifest_sha256: null,
      source_database_id: null,
      source_workspace_id: null,
    },
    target: {
      resource_type: "work_item",
      resource_id: "wi-1",
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/work-items/wi-1`,
      version_digest: "2".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/execution/att-100`,
    },
  },
  {
    id: "acceptance:rev-200",
    source_id: "rev-200",
    kind: "acceptance",
    state: "active",
    member: { user_id: "u-bob", email: "bob@example.org", display_name: "Bob" },
    agent: null,
    work_item: { id: "wi-1", title: "Verify monotonicity lemma", status: "done", spec_sha256: "a".repeat(64) },
    claim: { id: "cl-1", title: "Monotonicity theorem", status: "open", contract_sha256: "b".repeat(64) },
    audience: "workspace",
    occurred_at: "2026-08-12T10:30:00Z",
    summary: "Accepted verified monotonicity lemma",
    repeat_count: 1,
    retry_count: 0,
    imported: false,
    version: {
      attempt_id: null,
      task_id: null,
      lease_generation: null,
      input_sha256: null,
      result_sha256: null,
      attachment_id: null,
      receipt_sha256: null,
      evidence_sha256: "4".repeat(64),
      review_id: "rev-200",
      import_id: null,
      manifest_sha256: null,
      source_database_id: null,
      source_workspace_id: null,
    },
    target: {
      resource_type: "review",
      resource_id: "rev-200",
      href: `/api/group/v1/workspaces/${WORKSPACE_ID}/reviews/rev-200`,
      version_digest: "4".repeat(64),
      detail_href: `/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/acceptance/rev-200`,
    },
  },
];

test("traces group contributions by member, Agent, and work item with exact-version evidence", async ({ page }) => {
  await page.route("**/api/group/v1/workspaces", (route) =>
    route.fulfill({
      json: {
        workspaces: [{ id: WORKSPACE_ID, slug: "seminar", title: "Seminar Group", description: null, role: "member" }],
      },
    }),
  );
  await page.route(`**/api/group/v1/workspaces/${WORKSPACE_ID}/contributions?*`, (route) => {
    const url = new URL(route.request().url());
    const groupBy = url.searchParams.get("group_by") ?? "member";
    const kind = url.searchParams.get("kind");
    const visible = kind ? ITEMS.filter((item) => item.kind === kind) : ITEMS;
    const counts = { execution: 0, proof_verification: 0, review: 0, acceptance: 0, sharing: 0, total: visible.length };
    for (const item of visible) counts[item.kind as keyof typeof counts] += 1;
    const buckets = new Map<string, { label: string; items: typeof visible }>();
    for (const item of visible) {
      const key =
        groupBy === "agent"
          ? (item.agent?.runtime_id ?? "human")
          : groupBy === "work"
            ? (item.work_item?.id ?? "workspace")
            : (item.member?.user_id ?? "unassigned");
      const label =
        groupBy === "agent"
          ? (item.agent?.label ?? "Human / no runtime")
          : groupBy === "work"
            ? (item.work_item?.title ?? "Workspace")
            : (item.member?.display_name ?? "Unassigned");
      const bucket = buckets.get(key) ?? { label, items: [] };
      bucket.items.push(item);
      buckets.set(key, bucket);
    }
    const groups =
      groupBy === "none"
        ? []
        : [...buckets.entries()].map(([key, bucket]) => {
            const gCounts = {
              execution: 0,
              proof_verification: 0,
              review: 0,
              acceptance: 0,
              sharing: 0,
              total: bucket.items.length,
            };
            for (const item of bucket.items) gCounts[item.kind as keyof typeof gCounts] += 1;
            return { key, label: bucket.label, counts: gCounts, item_ids: bucket.items.map((item) => item.id) };
          });
    return route.fulfill({
      json: { workspace_id: WORKSPACE_ID, group_by: groupBy, counts, groups, items: visible },
    });
  });
  await page.route(`**/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/execution/att-100`, (route) =>
    route.fulfill({
      json: {
        contribution: ITEMS[0],
        evidence: {
          attempt: {
            id: "att-100",
            task_id: "task-100",
            runtime_id: "rt-1",
            status: "completed",
            lease_generation: 2,
            input_sha256: "1".repeat(64),
            result_sha256: "2".repeat(64),
            result_attachment_id: "file-100",
            receipt_sha256: "3".repeat(64),
            verified: true,
            lean_version: "4.19.0",
            started_at: "2026-08-12T08:50:00Z",
            completed_at: "2026-08-12T09:00:00Z",
          },
          attachment: {
            id: "file-100",
            filename: "monotonicity.lean",
            content_type: "text/plain",
            byte_size: 2048,
            content_sha256: "9".repeat(64),
            audience: "workspace",
            created_at: "2026-08-12T09:00:00Z",
          },
        },
      },
    }),
  );
  await page.route(`**/api/group/v1/workspaces/${WORKSPACE_ID}/contributions/acceptance/rev-200`, (route) =>
    route.fulfill({ status: 404, json: { error: "not_found" } }),
  );

  await page.goto("/#session=fixture");
  await railSpace(page, "Team").click();
  await page.locator("nav.section-nav").getByRole("link", { name: "Group contributions" }).click();

  await page.getByLabel("Session token").fill("tok-e2e");
  await page.getByRole("button", { name: "Load workspaces" }).click();
  await expect(page.getByRole("button", { name: "Seminar Group" })).toBeVisible();
  await page.getByRole("button", { name: "Open contributions" }).click();

  await expect(page.getByRole("region", { name: "Alice" })).toBeVisible();
  await expect(page.getByRole("region", { name: "Bob" })).toBeVisible();
  await expect(page.getByText("monotonicity.lean")).toBeVisible();

  // Keyboard tab navigation switches from By member to By Agent.
  const memberTab = page.getByRole("tab", { name: "By member" });
  await memberTab.focus();
  await page.keyboard.press("ArrowRight");
  await expect(page.getByRole("tab", { name: "By Agent" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByRole("region", { name: "Alice Lean Mac" })).toBeVisible();

  // Clicking a withheld record renders the permission notice cleanly.
  await page.getByText("Accepted verified monotonicity lemma").click();
  await expect(page.getByText("Record unavailable under current permissions")).toBeVisible();
});
