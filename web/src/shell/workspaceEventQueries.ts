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
  const dispatch = () => add("project-canvas-dispatch", session);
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
        dispatch();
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
        dispatch();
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
            dispatch();
            break;
          case "proof":
            add("atlas");
            add("project-canvas-claims", session);
            add("progress");
            add("activity", ...claim);
            add("team");
            inbox();
            dispatch();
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
            dispatch();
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

export type RecordedWorkbenchAction =
  | { kind: "premise-propose"; claimId: string }
  | { kind: "premise-decide"; claimId: string; decision: "reject" | "revise"; revisedClaimId?: string }
  | { kind: "theorem-draft" }
  | { kind: "theorem-confirm" }
  | { kind: "theorem-goal"; claimId: string }
  | { kind: "intake" }
  | { kind: "claim-codes"; claimId?: string | null };

export type RefreshResult = {
  failed: readonly (readonly string[])[];
};

/** #582: return only the query keys affected by a recorded workbench write (never release updates, chats, or project list). */
export function recordedWorkbenchQueries(action: RecordedWorkbenchAction, session: string): string[][] {
  const keys = new Map<string, string[]>();
  const add = (...key: string[]) => keys.set(JSON.stringify(key), key);
  const inbox = () => add("inbox", session);
  const claimIndexes = () => {
    add("claims");
    add("project-canvas-claims", session);
    add("project-canvas-foundations", session);
    add("atlas");
  };

  switch (action.kind) {
    case "premise-propose":
      add("graph", action.claimId);
      inbox();
      break;
    case "premise-decide":
      add("graph", action.claimId);
      if (action.revisedClaimId) add("graph", action.revisedClaimId);
      inbox();
      add("decision-records", session);
      if (action.decision === "revise") {
        claimIndexes();
        add("library");
        add("proof-task", session, action.claimId);
        add("impact", action.claimId);
      }
      break;
    case "theorem-draft":
      add("manual-theorems", session);
      inbox();
      break;
    case "theorem-confirm":
      add("manual-theorems", session);
      add("library");
      add("project-canvas-foundations", session);
      inbox();
      add("decision-records", session);
      add("goal-review", session);
      add("intake-review", session);
      break;
    case "theorem-goal":
      claimIndexes();
      add("graph", action.claimId);
      inbox();
      add("decision-records", session);
      break;
    case "intake":
      add("project-intake-drafts", session);
      add("intake-review", session);
      inbox();
      claimIndexes();
      add("library");
      add("decision-records", session);
      break;
    case "claim-codes":
      add("claims");
      add("project-canvas-claims", session);
      add("atlas");
      if (action.claimId) add("graph", action.claimId);
      else add("graph");
      break;
  }

  return [...keys.values()];
}

/**
 * #582: mark affected queries stale without redundant fetches, refetch active ones once,
 * and report any query keys whose refresh read failed so callers can offer read-only retry.
 */
export async function refreshRecordedQueries(
  queries: QueryClient,
  queryKeys: readonly (readonly string[])[],
): Promise<RefreshResult> {
  const unique = [...new Map(queryKeys.map((key) => [JSON.stringify(key), key])).values()];
  const failed: (readonly string[])[] = [];
  await Promise.all(
    unique.map(async (queryKey) => {
      await queries.invalidateQueries({ queryKey, refetchType: "none" });
      if (queries.getQueryCache().findAll({ queryKey, type: "active" }).length === 0) return;
      try {
        await queries.refetchQueries({ queryKey, type: "active" }, { throwOnError: true });
      } catch {
        failed.push(queryKey);
      }
    }),
  );
  return { failed };
}
