// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from "vitest";
import type { DispatchRunSnapshot } from "../api/projectCanvas";
import { recentDispatchChanges, summarizeDispatchByClaim, summarizeDispatchTotals } from "./ProjectCanvasDispatch";

const SAMPLE_RUN: DispatchRunSnapshot = {
  run: { id: "run-1", claim_id: "claim-1", status: "active" },
  routes: [
    {
      route_key: "r1",
      title: "Direct route",
      status: "refuted",
      status_reason: "counterexample found",
      refutation_receipt_id: "rcpt-refute-1",
    },
    { route_key: "r2", title: "Lemma route", status: "active" },
  ],
  tasks: [
    {
      id: "t1",
      route_key: "r2",
      goal_summary: "Key lemma",
      status: "verified",
      attempts: [
        { generation: 1, outcome: "recoverable_runtime_failure" },
        { generation: 2, outcome: "delivery_ready_for_verification", receipt_id: "rcpt-lemma-1" },
      ],
    },
    { id: "t2", route_key: "r2", goal_summary: "Downstream A", status: "ready" },
    { id: "t3", route_key: "r2", goal_summary: "Downstream B", status: "ready" },
  ],
  events: [
    { seq: 1, event_type: "task.claimed", route_key: "r2", task_id: "t1" },
    { seq: 2, event_type: "route.refuted", route_key: "r1", receipt_id: "rcpt-refute-1", reason: "counterexample" },
    { seq: 3, event_type: "task.verified", route_key: "r2", task_id: "t1", receipt_id: "rcpt-lemma-1" },
    { seq: 4, event_type: "task.unlocked", route_key: "r2", task_id: "t2" },
    { seq: 5, event_type: "task.unlocked", route_key: "r2", task_id: "t3" },
  ],
  replayed: {
    open_blockers: [],
    open_blocker_count: 1,
    resolved_blocker_count: 0,
    verified_task_ids: ["t1"],
    unlocked_counts: { t2: 1, t3: 1 },
    refuted_routes: { r1: { route_key: "r1", receipt_id: "rcpt-refute-1", reason: "counterexample" } },
    needs_recheck_task_ids: ["t4"],
    unknown_outcome_task_ids: [],
    event_count: 5,
  },
};

describe("ProjectCanvasDispatch helpers (#366)", () => {
  it("aggregates totals and per-claim route markers from replayed #365 state", () => {
    const totals = summarizeDispatchTotals([SAMPLE_RUN]);
    expect(totals).toEqual({
      refutedRoutes: 1,
      unlockedTasks: 2,
      verifiedTasks: 1,
      needsRecheck: 1,
      openBlockers: 1,
      runCount: 1,
    });

    const byClaim = summarizeDispatchByClaim([SAMPLE_RUN]);
    expect(byClaim.get("claim-1")?.refutedRoutes).toBe(1);
    expect(byClaim.get("claim-1")?.unlockedTasks).toBe(2);
  });

  it("prioritizes milestone/refutation/unlock events newest first and filters routine events", () => {
    const changes = recentDispatchChanges([SAMPLE_RUN]);
    expect(changes.map((item) => item.event.seq)).toEqual([5, 4, 3, 2]);
    expect(changes.some((item) => item.event.event_type === "task.claimed")).toBe(false);
  });
});
