import type { QueryClient } from "@tanstack/react-query";
import { autoAssignmentDetailKey, autoAssignmentKey } from "../api/autoAssignment";
import { proofNotePinsPrefix } from "../api/proofNotePins";
import { offerRunsKey, researchIssuesKey, squadRunKey, squadRunsKey } from "../api/squadRuns";
import type { WorkspaceRefresh } from "../api/workspaceEvents";

export function refreshWorkspaceQuery(queries: QueryClient, queryKey: readonly string[]) {
  // Refetch cancels existing reads with cached data, but reuses an unfinished first read.
  void queries.cancelQueries({
    queryKey,
    type: "active",
    predicate: ({ state }) => state.data === undefined && state.fetchStatus !== "idle",
  });
  void queries.invalidateQueries({ queryKey });
}

/** Return only the live read models affected by a batch of committed events. */
export function workspaceEventQueries(events: readonly WorkspaceRefresh[], session: string) {
  const keys = new Map<string, string[]>();
  const add = (...key: string[]) => keys.set(JSON.stringify(key), key);
  const inbox = () => add("inbox", session);
  const foundations = () => add("project-canvas-foundations", session);
  const privatePins = () => add(...proofNotePinsPrefix(session));
  const claimIndexes = () => {
    add("claims");
    add("project-canvas-claims", session);
    foundations();
  };
  const clarifications = () => add("clarification", session);
  const goals = () => add("goal-review", session);
  const intakeReview = () => add("intake-review", session);
  const decisionRecords = () => add("decision-records", session);
  const intake = () => {
    add("project-intake-drafts", session);
    add("manual-theorems", session);
    intakeReview();
  };
  const runtime = () => {
    add("team");
    add("threads");
    add("activity");
    add("proof-task", session);
    add(...squadRunsKey(session));
  };

  for (const event of events) {
    switch (event.kind) {
      case "library":
      case "basis-item":
        inbox();
        goals();
        intakeReview();
        decisionRecords();
        add("library");
        foundations();
        if (event.kind === "basis-item") {
          add("atlas");
          add("graph");
          add("proof-task", session);
          add("threads");
        }
        break;
      case "recheck":
        inbox();
        goals();
        intakeReview();
        decisionRecords();
        clarifications();
        claimIndexes();
        add("atlas");
        add("library");
        add("progress");
        add("graph");
        add("impact");
        add("proof-task", session);
        add("threads");
        break;
      case "basis":
      case "claim":
        if (event.kind === "claim") privatePins();
        inbox();
        goals();
        decisionRecords();
        clarifications();
        claimIndexes();
        add("atlas");
        add("graph", event.claimId);
        add("impact", event.claimId);
        add("proof-task", session, event.claimId);
        add("threads");
        if (event.kind === "basis") add("library");
        break;
      case "job":
        add("team");
        add("progress");
        add("proof-task", session, event.claimId);
        add("activity", event.claimId);
        add("threads");
        break;
      case "proof":
      case "proof-result":
      case "evidence":
        inbox();
        if (event.kind !== "proof") {
          decisionRecords();
          add("atlas");
          add("project-canvas-claims", session);
          add("graph", event.claimId);
          add("threads");
        }
        add("progress");
        add("proof-task", session, event.claimId);
        add("activity", event.claimId);
        break;
      case "runtime":
        runtime();
        break;
      case "source":
        add(...researchIssuesKey(session));
        break;
      case "agent-work":
        add("agent-work", session);
        break;
      case "squad":
        add(...squadRunKey(session, event.runId));
        add(...offerRunsKey(session, event.offerId));
        add(...squadRunsKey(session), "research-board");
        add(...autoAssignmentDetailKey(session, event.offerId));
        add(...autoAssignmentKey(session), "board");
        break;
      case "change": {
        const claim = event.claimId ? [event.claimId] : [];
        const proofTask = () => add("proof-task", session, ...claim);
        const graph = () => {
          add("graph", ...claim);
          add("impact", ...claim);
          proofTask();
          add("threads");
        };
        const claims = () => {
          claimIndexes();
          add("atlas");
          inbox();
          graph();
        };
        switch (event.area) {
          case "activity":
            if (!event.claimId) {
              goals();
              add(...researchIssuesKey(session));
              add(...autoAssignmentKey(session));
            }
            add("conversations", session);
            add("activity", ...claim);
            add("threads");
            add("team");
            break;
          case "operations":
            add("team");
            add("progress");
            proofTask();
            inbox();
            break;
          case "proof":
            add("atlas");
            add("project-canvas-claims", session);
            add("progress");
            add("activity", ...claim);
            add("team");
            inbox();
            graph();
            break;
          case "claim":
            privatePins();
            decisionRecords();
            clarifications();
            claims();
            break;
          case "clarification":
            decisionRecords();
            clarifications();
            goals();
            claims();
            break;
          case "intake":
          case "library":
            intake();
            decisionRecords();
            goals();
            add("library");
            claims();
            break;
          case "workspace":
            privatePins();
            add("conversations", session);
            add("agent-work", session);
            add(...researchIssuesKey(session));
            add(...autoAssignmentKey(session));
            goals();
            clarifications();
            intake();
            decisionRecords();
            runtime();
            add("library");
            add("progress");
            add("graph");
            add("impact");
            claimIndexes();
            add("atlas");
            inbox();
            break;
        }
        break;
      }
    }
  }
  // Global withdrawals cover the same active queries as any narrower claim hints.
  return [...keys.values()].filter(
    (key) => !key.some((_part, index) => index > 0 && keys.has(JSON.stringify(key.slice(0, index)))),
  );
}
