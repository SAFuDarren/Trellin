import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { describe, expect, it, vi } from "vitest";
import type { WorkspaceRefresh } from "../api/workspaceEvents";
import { recordedWorkbenchQueries, refreshRecordedQueries, workspaceEventQueries } from "./workspaceEventQueries";

describe("Workspace event read models", () => {
  it("refreshes private pins once per session for claim changes and full workspace refreshes", () => {
    const relevant: WorkspaceRefresh[] = [
      { kind: "claim", claimId: "claim" },
      { kind: "change", area: "claim", claimId: "claim" },
      { kind: "change", area: "claim" },
      { kind: "change", area: "workspace" },
    ];
    const unrelated: WorkspaceRefresh[] = [
      { kind: "runtime" },
      { kind: "job", claimId: "claim" },
      { kind: "agent-work" },
      { kind: "change", area: "activity" },
      { kind: "change", area: "operations" },
    ];
    const pinKeys = (events: WorkspaceRefresh[]) =>
      workspaceEventQueries(events, "active").filter(([name]) => name === "proof-note-pins");
    for (const event of relevant) expect(pinKeys([event])).toEqual([["proof-note-pins", "active"]]);
    expect(pinKeys([...relevant, ...unrelated])).toEqual([["proof-note-pins", "active"]]);
    expect(pinKeys(unrelated)).toEqual([]);
  });

  it("refreshes active intake drafts and theorem records when their committed area changes", () => {
    const keys = workspaceEventQueries(
      [
        { kind: "change", area: "intake", claimId: "claim" },
        { kind: "change", area: "clarification", claimId: "claim" },
      ],
      "session",
    );
    expect(keys).toEqual([
      ["project-intake-drafts", "session"],
      ["manual-theorems", "session"],
      ["intake-review", "session"],
      ["decision-records", "session"],
      ["goal-review", "session"],
      ["library"],
      ["claims"],
      ["project-canvas-claims", "session"],
      ["project-canvas-foundations", "session"],
      ["atlas"],
      ["inbox", "session"],
      ["graph", "claim"],
      ["impact", "claim"],
      ["proof-task", "session", "claim"],
      ["threads"],
      ["clarification", "session"],
    ]);
  });

  it("limits clock and liveness updates to runtime views and drops covered narrow keys", () => {
    expect(
      workspaceEventQueries([{ kind: "change", area: "activity", claimId: "claim" }, { kind: "runtime" }], "session"),
    ).toEqual([
      ["conversations", "session"],
      ["threads"],
      ["team"],
      ["activity"],
      ["proof-task", "session"],
      ["squad-runs", "session"],
    ]);
  });

  it("refreshes project foundations when current scopes or Library basis states change", () => {
    const refreshEvents: WorkspaceRefresh[] = [
      { kind: "library" },
      { kind: "basis-item" },
      { kind: "recheck" },
      { kind: "basis", claimId: "claim" },
      { kind: "claim", claimId: "claim" },
      { kind: "change", area: "claim", claimId: "claim" },
      { kind: "change", area: "library" },
      { kind: "change", area: "workspace" },
    ];
    for (const event of refreshEvents) {
      expect(workspaceEventQueries([event], "session")).toContainEqual(["project-canvas-foundations", "session"]);
    }
  });

  it("refreshes conversations for recorded proof passes, job changes, and graph changes", () => {
    for (const kind of ["proof-result", "job", "claim", "basis"] as const) {
      expect(workspaceEventQueries([{ kind, claimId: "claim" }], "session")).toContainEqual(["threads"]);
    }
    expect(workspaceEventQueries([{ kind: "change", area: "claim", claimId: "claim" }], "session")).toContainEqual([
      "threads",
    ]);
  });

  it("refreshes agent work without treating a delivery as proof evidence", () => {
    expect(workspaceEventQueries([{ kind: "agent-work" }], "session")).toEqual([["agent-work", "session"]]);
  });

  it("refreshes only the affected run and offer history on repeated Squad hints", () => {
    const hint = { kind: "squad", offerId: "offer", runId: "run" } as const;
    expect(workspaceEventQueries([hint, hint], "session")).toEqual([
      ["squad-runs", "session", "run", "run"],
      ["squad-runs", "session", "offer", "offer"],
      ["squad-runs", "session", "research-board"],
      ["work-auto-assignment", "session", "offer"],
      ["work-auto-assignment", "session", "board"],
    ]);
  });

  it("reloads offered issues and automatic dispatch when the workspace records unscoped activity", () => {
    expect(workspaceEventQueries([{ kind: "change", area: "activity" }], "session")).toContainEqual([
      "work-auto-assignment",
      "session",
    ]);
    expect(workspaceEventQueries([{ kind: "change", area: "activity" }], "session")).toContainEqual([
      "research-issues",
      "session",
    ]);
  });

  it("refreshes intake-review only for intake, library, basis-item, recheck, and workspace events", () => {
    const refreshEvents: WorkspaceRefresh[] = [
      { kind: "change", area: "intake" },
      { kind: "library" },
      { kind: "change", area: "library" },
      { kind: "basis-item" },
      { kind: "recheck" },
      { kind: "change", area: "workspace" },
    ];
    for (const event of refreshEvents) {
      expect(workspaceEventQueries([event], "session")).toContainEqual(["intake-review", "session"]);
    }

    const unrelatedEvents: WorkspaceRefresh[] = [
      { kind: "claim", claimId: "claim" },
      { kind: "basis", claimId: "claim" },
      { kind: "proof", claimId: "claim" },
      { kind: "proof-result", claimId: "claim" },
      { kind: "evidence", claimId: "claim" },
      { kind: "job", claimId: "claim" },
      { kind: "runtime" },
      { kind: "agent-work" },
      { kind: "change", area: "activity", claimId: "claim" },
      { kind: "change", area: "operations" },
      { kind: "change", area: "proof", claimId: "claim" },
      { kind: "change", area: "claim", claimId: "claim" },
      { kind: "change", area: "clarification", claimId: "claim" },
    ];
    for (const event of unrelatedEvents) {
      expect(workspaceEventQueries([event], "session")).not.toContainEqual(["intake-review", "session"]);
    }
  });

  it("refreshes decision-records for decision-producing events without broadening unrelated updates", () => {
    const decisionEvents: WorkspaceRefresh[] = [
      { kind: "change", area: "intake" },
      { kind: "library" },
      { kind: "change", area: "library" },
      { kind: "basis-item" },
      { kind: "basis", claimId: "claim" },
      { kind: "claim", claimId: "claim" },
      { kind: "change", area: "claim", claimId: "claim" },
      { kind: "change", area: "clarification", claimId: "claim" },
      { kind: "proof-result", claimId: "claim" },
      { kind: "evidence", claimId: "claim" },
      { kind: "recheck" },
      { kind: "change", area: "workspace" },
    ];
    for (const event of decisionEvents) {
      expect(workspaceEventQueries([event], "session")).toContainEqual(["decision-records", "session"]);
    }

    const unrelatedEvents: WorkspaceRefresh[] = [
      { kind: "job", claimId: "claim" },
      { kind: "proof", claimId: "claim" },
      { kind: "runtime" },
      { kind: "agent-work" },
      { kind: "change", area: "activity", claimId: "claim" },
      { kind: "change", area: "operations" },
      { kind: "change", area: "proof", claimId: "claim" },
    ];
    for (const event of unrelatedEvents) {
      expect(workspaceEventQueries([event], "session")).not.toContainEqual(["decision-records", "session"]);
    }
  });

  it("scopes recorded premise and theorem refreshes away from unrelated views (#582)", () => {
    const unrelated = [
      "release-updates",
      "conversations",
      "agent-work",
      "desktop-projects",
      "team",
      "team-agents",
      "model-connections",
    ];
    const actions = [
      { kind: "premise-propose" as const, claimId: "claim-1" },
      { kind: "premise-decide" as const, claimId: "claim-1", decision: "reject" as const },
      { kind: "premise-decide" as const, claimId: "claim-1", decision: "revise" as const, revisedClaimId: "claim-2" },
      { kind: "theorem-draft" as const },
      { kind: "theorem-confirm" as const },
      { kind: "theorem-goal" as const, claimId: "claim-1" },
    ];
    for (const action of actions) {
      const keys = recordedWorkbenchQueries(action, "s1");
      for (const prefix of unrelated) {
        expect(
          keys.some(([head]) => head === prefix),
          `${action.kind}:${prefix}`,
        ).toBe(false);
      }
    }
    expect(recordedWorkbenchQueries({ kind: "premise-propose", claimId: "claim-1" }, "s1")).toEqual([
      ["graph", "claim-1"],
      ["inbox", "s1"],
    ]);
    expect(recordedWorkbenchQueries({ kind: "theorem-draft" }, "s1")).toEqual([
      ["manual-theorems", "s1"],
      ["inbox", "s1"],
    ]);
    expect(recordedWorkbenchQueries({ kind: "theorem-confirm" }, "s1")).toContainEqual(["manual-theorems", "s1"]);
    expect(recordedWorkbenchQueries({ kind: "theorem-confirm" }, "s1")).toContainEqual(["library"]);
  });

  it("reports failed active refreshes for read-only retry without refetching inactive keys (#582)", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    let fail = false;
    const activeFn = vi.fn(async () => {
      if (fail) throw new Error("temporary read error");
      return { ok: true };
    });
    const inactiveFn = vi.fn(async () => ({ items: [] }));

    await client.prefetchQuery({ queryKey: ["library"], queryFn: inactiveFn });
    await client.prefetchQuery({ queryKey: ["graph", "c1"], queryFn: activeFn });
    const observer = new QueryObserver(client, {
      queryKey: ["graph", "c1"],
      queryFn: activeFn,
      staleTime: Infinity,
    });
    const unsubscribe = observer.subscribe(() => {});
    try {
      fail = true;
      const first = await refreshRecordedQueries(client, [["graph", "c1"], ["library"]]);
      expect(first.failed).toEqual([["graph", "c1"]]);
      expect(activeFn).toHaveBeenCalledTimes(2);
      expect(inactiveFn).toHaveBeenCalledTimes(1);
      expect(client.getQueryState(["library"])?.isInvalidated).toBe(true);

      fail = false;
      const retry = await refreshRecordedQueries(client, first.failed);
      expect(retry.failed).toEqual([]);
      expect(activeFn).toHaveBeenCalledTimes(3);
      expect(client.getQueryData(["graph", "c1"])).toEqual({ ok: true });
    } finally {
      unsubscribe();
      client.clear();
    }
  });
});
