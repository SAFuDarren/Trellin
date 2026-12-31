// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";

const WORKSPACE = "11600000-0000-4000-8000-000000000001";
const PLAN_ID = "11600000-0000-4000-8000-000000000010";
const CLAIM_ID = "11600000-0000-4000-8000-000000000020";

test("coordinates a 2-agent multi-stage directive from Personal Agent with approval, failure recovery, and result reopen", async ({
  page,
}) => {
  let plans: Array<Record<string, unknown>> = [];

  await page.route("**/api/coordinator/plans/create", async (route) => {
    const body = route.request().postDataJSON();
    const created = {
      id: PLAN_ID,
      revision: 1,
      workspace_id: WORKSPACE,
      thread_id: null,
      origin_href: "#chat/coordinator",
      claim_id: CLAIM_ID,
      claim_title: body.claim_title || "Stability lemma",
      directive: body.directive,
      status: "awaiting_approval",
      next_action: "approve_plan",
      applied_preferences: [
        { id: "pref-1", title: "Verify counterexamples first", scope: "project", kind: "explicit" },
      ],
      clarifications: [],
      steps: [
        {
          id: "step-1",
          order: 1,
          title: "Draft and check formal proof (Stability lemma)",
          role_hint: "execute",
          assigned_agent_id: "ag-1",
          assigned_agent_name: "Lean Prover",
          depends_on: [],
          status: "needs_approval",
          waiting_reason: "Waiting for researcher plan approval",
          requires_approval: true,
          approved: false,
          result_summary: "",
          result_href: `#claims/${CLAIM_ID}`,
          error_message: "",
          attempt_count: 0,
          updated_at: "2026-12-30T10:00:00Z",
        },
        {
          id: "step-2",
          order: 2,
          title: "Independent review and verification gate (Stability lemma)",
          role_hint: "review",
          assigned_agent_id: "ag-2",
          assigned_agent_name: "Independent Reviewer",
          depends_on: ["step-1"],
          status: "waiting_dependency",
          waiting_reason: "Waiting on step 1",
          requires_approval: true,
          approved: false,
          result_summary: "",
          result_href: `#claims/${CLAIM_ID}`,
          error_message: "",
          attempt_count: 0,
          updated_at: "2026-12-30T10:00:00Z",
        },
      ],
      reports: [
        {
          id: "rep-1",
          kind: "plan_created",
          message: "Planned 2 coordinated steps.",
          href: "#chat/coordinator",
          created_at: "2026-12-30T10:00:00Z",
        },
      ],
      linked_notification_ids: [],
      created_at: "2026-12-30T10:00:00Z",
      updated_at: "2026-12-30T10:00:00Z",
    };
    plans = [created];
    await route.fulfill({ json: { plan: created } });
  });

  await page.route("**/api/coordinator/plans/approve", async (route) => {
    const body = route.request().postDataJSON();
    const cur = structuredClone(plans[0]!) as Record<string, unknown>;
    const steps = cur.steps as Array<Record<string, unknown>>;
    cur.revision = Number(cur.revision) + 1;
    if (!body.step_id || body.step_id === "step-1") {
      cur.status = "running";
      steps[0]!.status = "running";
      steps[0]!.approved = true;
      steps[0]!.waiting_reason = "";
    } else {
      cur.status = "running";
      steps[1]!.status = "running";
      steps[1]!.approved = true;
      steps[1]!.waiting_reason = "";
    }
    plans = [cur];
    await route.fulfill({ json: { plan: cur } });
  });

  await page.route("**/api/coordinator/plans/step", async (route) => {
    const body = route.request().postDataJSON();
    const cur = structuredClone(plans[0]!) as Record<string, unknown>;
    const steps = cur.steps as Array<Record<string, unknown>>;
    cur.revision = Number(cur.revision) + 1;
    const step = steps.find((s) => s.id === body.step_id)!;
    if (body.action === "fail") {
      step.status = "failed";
      step.error_message = "Lean tactic timed out";
      cur.status = "attention_needed";
      (cur.linked_notification_ids as string[]).push("notif-1");
    } else if (body.action === "retry") {
      step.status = "running";
      step.error_message = "";
      cur.status = "running";
    } else if (body.action === "complete") {
      step.status = "completed";
      step.result_summary = body.result_summary;
      if (step.id === "step-1") {
        cur.status = "awaiting_approval";
        steps[1]!.status = "needs_approval";
      } else {
        cur.status = "completed";
        cur.next_action = "reopen_results";
      }
    }
    plans = [cur];
    await route.fulfill({ json: { plan: cur } });
  });

  await page.route("**/api/coordinator/plans*", (route) => route.fulfill({ json: { workspace_id: WORKSPACE, plans } }));

  await page.goto("/#session=fixture");
  await page.evaluate(() => {
    window.location.hash = "#chat/coordinator";
  });

  await expect(page.getByRole("heading", { name: "Personal Agent coordinator" })).toBeVisible();
  await page
    .getByLabel("What should be coordinated next?")
    .fill("Prove the stability lemma in Lean and run an independent review.");
  await page.getByRole("button", { name: "Build plan" }).click();

  await expect(page.getByText("Verify counterexamples first")).toBeVisible();
  await expect(page.getByText("Lean Prover", { exact: true })).toBeVisible();
  await expect(page.getByText("Independent Reviewer", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Approve plan" }).click();
  await page.getByRole("button", { name: "Report failure" }).click();
  await expect(page.getByText("Lean tactic timed out")).toBeVisible();

  await page.getByRole("button", { name: "Retry step" }).click();
  await page.getByRole("button", { name: "Mark complete" }).click();
  await page.getByRole("button", { name: "Approve step" }).click();
  await page.getByRole("button", { name: "Mark complete" }).click();

  await expect(page.getByRole("link", { name: "Open result in context" }).first()).toHaveAttribute(
    "href",
    `#claims/${CLAIM_ID}`,
  );
});
