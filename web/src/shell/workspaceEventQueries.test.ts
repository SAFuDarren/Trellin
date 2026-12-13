import { describe, expect, it } from "vitest";
import type { WorkspaceRefresh } from "../api/workspaceEvents";
import { workspaceEventQueries } from "./workspaceEventQueries";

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
});
