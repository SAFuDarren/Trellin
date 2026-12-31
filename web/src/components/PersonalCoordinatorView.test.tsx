// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import i18n from "../i18n";
import type { CoordinatorPlan } from "../api/coordinator";
import { PersonalCoordinatorView } from "./PersonalCoordinatorView";

const WORKSPACE = "11600000-0000-4000-8000-000000000001";
const PLAN_ID = "11600000-0000-4000-8000-000000000010";
const CLAIM_ID = "11600000-0000-4000-8000-000000000020";

function initialPlan(): CoordinatorPlan {
  return {
    id: PLAN_ID,
    revision: 1,
    workspace_id: WORKSPACE,
    thread_id: null,
    origin_href: "#chat/coordinator",
    claim_id: CLAIM_ID,
    claim_title: "Stability lemma",
    directive: "Prove the stability lemma in Lean and run an independent review.",
    status: "awaiting_approval",
    next_action: "approve_plan",
    applied_preferences: [{ id: "pref-1", title: "Verify counterexamples first", scope: "project", kind: "explicit" }],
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
        waiting_reason: "Waiting on Draft and check formal proof (Stability lemma)",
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
}

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await i18n.changeLanguage("en");
});

describe("PersonalCoordinatorView", () => {
  it("runs a 2-agent directive through plan review, approval, recoverable failure, retry, and result link", async () => {
    let plans: CoordinatorPlan[] = [];
    const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
      if (path === "/api/coordinator/plans/create" && init?.method === "POST") {
        plans = [initialPlan()];
        return Response.json({ plan: plans[0] });
      }
      if (path === "/api/coordinator/plans/approve" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        plans = plans.map((plan) => {
          if (plan.id !== body.plan_id) return plan;
          const next = structuredClone(plan);
          next.revision += 1;
          if (!body.step_id || body.step_id === "step-1") {
            next.status = "running";
            next.steps[0]!.status = "running";
            next.steps[0]!.approved = true;
            next.steps[0]!.waiting_reason = "";
          } else if (body.step_id === "step-2") {
            next.status = "running";
            next.steps[1]!.status = "running";
            next.steps[1]!.approved = true;
            next.steps[1]!.waiting_reason = "";
          }
          return next;
        });
        return Response.json({ plan: plans[0] });
      }
      if (path === "/api/coordinator/plans/step" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        plans = plans.map((plan) => {
          if (plan.id !== body.plan_id) return plan;
          const next = structuredClone(plan);
          next.revision += 1;
          const step = next.steps.find((s) => s.id === body.step_id)!;
          if (body.action === "fail") {
            step.status = "failed";
            step.error_message = body.error_message;
            next.status = "attention_needed";
            next.linked_notification_ids.push("notif-1");
          } else if (body.action === "retry") {
            step.status = "running";
            step.error_message = "";
            next.status = "running";
          } else if (body.action === "complete") {
            step.status = "completed";
            step.result_summary = body.result_summary;
            if (step.id === "step-1") {
              next.status = "awaiting_approval";
              next.steps[1]!.status = "needs_approval";
            } else {
              next.status = "completed";
              next.next_action = "reopen_results";
            }
          }
          return next;
        });
        return Response.json({ plan: plans[0] });
      }
      return Response.json({ workspace_id: WORKSPACE, plans });
    });
    vi.stubGlobal("fetch", fetchMock);

    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <PersonalCoordinatorView session="sess-coord" />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("No coordinated plans yet")).toBeTruthy();

    // Create a 2-agent directive
    fireEvent.change(screen.getByLabelText("What should be coordinated next?"), {
      target: { value: "Prove the stability lemma in Lean and run an independent review." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Build plan" }));

    expect(await screen.findByText("Verify counterexamples first")).toBeTruthy();
    expect(screen.getByText("Lean Prover")).toBeTruthy();
    expect(screen.getByText("Independent Reviewer")).toBeTruthy();

    // Approve plan -> step 1 runs
    fireEvent.click(screen.getByRole("button", { name: "Approve plan" }));
    expect(await screen.findByRole("button", { name: "Report failure" })).toBeTruthy();

    // Report failure -> recoverable retry button + linked #114 notification
    fireEvent.click(screen.getByRole("button", { name: "Report failure" }));
    expect(await screen.findByRole("button", { name: "Retry step" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "View 1 linked notification(s)" })).toBeTruthy();

    // Retry and complete step 1 -> step 2 awaits approval
    fireEvent.click(screen.getByRole("button", { name: "Retry step" }));
    fireEvent.click(await screen.findByRole("button", { name: "Mark complete" }));
    expect(await screen.findByRole("button", { name: "Approve step" })).toBeTruthy();

    // Approve and complete step 2 -> result link visible
    fireEvent.click(screen.getByRole("button", { name: "Approve step" }));
    fireEvent.click(await screen.findByRole("button", { name: "Mark complete" }));
    const openLinks = await screen.findAllByRole("link", { name: "Open result in context" });
    expect(openLinks[0]!.getAttribute("href")).toBe(`#claims/${CLAIM_ID}`);
  });

  it("renders Chinese empty state cleanly", async () => {
    await i18n.changeLanguage("zh-CN");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ workspace_id: WORKSPACE, plans: [] })),
    );
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <PersonalCoordinatorView session="sess-zh" />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("暂无多 Agent 协同计划")).toBeTruthy();
  });
});
