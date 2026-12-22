import { describe, expect, it, vi } from "vitest";
import type { AgentWorkSummary } from "../api/agentWork";
import { reviewItemHref } from "./reviewItems";
import type { ActivityRow } from "./workspaceActivity";
import {
  normalizePinnedRecords,
  resolveWaiting,
  shownWaiting,
  stepTarget,
  togglePinnedRecordList,
  waitingItems,
  waitingKind,
  waitingKindCounts,
  waitingReadStatus,
} from "./workContext";

const at = (minute: number) => ({
  at: `2026-11-25T10:${String(minute).padStart(2, "0")}:00Z`,
  kind: "updated" as const,
});

function review(id: string, state: "review" | "attention", minute: number): ActivityRow {
  return {
    id,
    source: "review",
    state,
    time: at(minute),
    item: {
      kind: "review_evidence",
      item_id: id,
      claim_id: null,
      claim_title: null,
      waiting_since: "",
      question: "",
      detail: null,
      priority: 1,
    },
  } as ActivityRow;
}
function job(id: string, state: string, minute: number): ActivityRow {
  return { id, source: "job", state: "attention", time: at(minute), job: { id, state } } as unknown as ActivityRow;
}
function work(id: string, status: string, minute: number, extra: Partial<AgentWorkSummary> = {}): ActivityRow {
  return {
    id,
    source: "work",
    state: "review",
    time: at(minute),
    task: { id, status, ...extra },
  } as unknown as ActivityRow;
}

describe("waiting reads", () => {
  it("retries only missing sources, including tasks that need an upgrade", () => {
    const ready = { isPending: false, isError: false, isFetching: false, error: null, refetch: vi.fn() };
    const reviews = { ...ready, isError: true, refetch: vi.fn() };
    const tasks = { ...ready, refetch: vi.fn() };
    const failed = waitingReadStatus(reviews, ready, tasks, false);
    expect(failed?.failures.map(({ reason }) => reason)).toEqual(["reviews", "upgrade"]);
    expect(failed?.retrying).toBe(false);
    failed?.retry();
    expect(reviews.refetch).toHaveBeenCalledOnce();
    expect(tasks.refetch).toHaveBeenCalledOnce();
    expect(ready.refetch).not.toHaveBeenCalled();
    expect(waitingReadStatus({ ...reviews, isFetching: true }, ready, tasks, true)?.retrying).toBe(true);
    expect(waitingReadStatus(ready, ready, tasks, true)).toBeNull();
  });
});

describe("waiting items", () => {
  it("keeps reviews, questions, failed runs and Agent deliveries that need a decision", () => {
    expect(waitingKind(review("a", "review", 1))).toBe("review");
    expect(waitingKind(review("b", "attention", 1))).toBe("question");
    expect(waitingKind(job("c", "failed", 1))).toBe("failed");
    expect(waitingKind(job("d", "succeeded", 1))).toBeNull();
    expect(waitingKind(work("e", "delivered", 1))).toBe("delivery");
    expect(waitingKind(work("f", "blocked", 1))).toBe("failed");
    expect(waitingKind(work("g", "accepted", 1))).toBeNull();
  });

  it("keeps only the decision for a managed run and retains manual review", () => {
    const id = "49849849-0000-4000-8000-000000000001";
    const squad_run = { run_id: id, stage: "execute" } as const;
    const decision = { kind: "review_squad_run", item_id: id };
    const blocked = review("blocker", "review", 6) as Extract<ActivityRow, { source: "review" }>;
    blocked.item = { ...blocked.item, ...decision };
    const rows = [
      work("managed-result", "delivered", 5, { squad_run }),
      work("managed-failure", "failed", 4, { squad_run }),
      work("archived-result", "delivered", 3, { archived_workspace_id: id }),
      work("manual", "delivered", 2),
      blocked,
    ];
    expect(waitingItems(rows).map(({ id }) => id)).toEqual(["blocker", "manual"]);
    expect(reviewItemHref(decision)).toBe(`#agent-work/research-issues/run/${id}`);
  });

  it("calls a scope, statement or source to confirm a confirmation, not a question (#340)", () => {
    const pending = (kind: string) => {
      const row = review(kind, "attention", 1) as Extract<ActivityRow, { source: "review" }>;
      return { ...row, item: { ...row.item, kind } } as ActivityRow;
    };
    expect(waitingKind(pending("confirm_intake"))).toBe("confirm");
    expect(waitingKind(pending("confirm_lean_statement"))).toBe("confirm");
    expect(waitingKind(pending("resolve_clarification"))).toBe("question");
    expect(waitingKind(pending("decide_condition"))).toBe("question");
  });

  it("lists the newest first and leaves out archived records", () => {
    const rows = [review("old", "review", 1), job("new", "failed", 9), work("mid", "delivered", 5)];
    expect(waitingItems(rows).map(({ id }) => id)).toEqual(["new", "mid", "old"]);
    expect(waitingItems(rows, new Set(["mid"])).map(({ id }) => id)).toEqual(["new", "old"]);
  });
});

describe("the side panel's place in the list", () => {
  const items = waitingItems([review("a", "review", 3), review("b", "review", 2), review("c", "review", 1)]);

  it("shows the item that took a decided item's place, or the last one", () => {
    expect(resolveWaiting(items, { id: "b", index: 1 })?.item.id).toBe("b");
    const afterDeciding = items.filter(({ id }) => id !== "b");
    expect(resolveWaiting(afterDeciding, { id: "b", index: 1 })?.item.id).toBe("c");
    const lastDecided = items.filter(({ id }) => id !== "c");
    expect(resolveWaiting(lastDecided, { id: "c", index: 2 })?.item.id).toBe("b");
    expect(resolveWaiting([], { id: "c", index: 2 })).toBeNull();
  });

  it("steps through waiting items and through the board's claims", () => {
    expect(stepTarget({ kind: "waiting", id: "a", index: 0 }, items, 1)).toEqual({
      kind: "waiting",
      id: "b",
      index: 1,
    });
    expect(stepTarget({ kind: "waiting", id: "a", index: 0 }, items, -1)).toBeNull();
    const claim = { kind: "claim" as const, id: "y", order: ["x", "y", "z"] };
    expect(stepTarget(claim, items, 1)).toEqual({ ...claim, id: "z" });
    expect(stepTarget(claim, items, -1)).toEqual({ ...claim, id: "x" });
    expect(stepTarget({ ...claim, id: "z" }, items, 1)).toBeNull();
  });
});

describe("the Needs you filter (#345)", () => {
  const items = waitingItems([
    review("a", "review", 1),
    review("b", "attention", 2),
    job("c", "failed", 3),
    review("d", "review", 4),
  ]);

  it("counts each kind present, in a fixed order, and leaves out kinds that are absent", () => {
    expect(waitingKindCounts(items)).toEqual([
      { kind: "review", count: 2 },
      { kind: "question", count: 1 },
      { kind: "failed", count: 1 },
    ]);
  });

  it("narrows the list to one kind and keeps every item when no kind is chosen", () => {
    expect(shownWaiting(items, "review").map((item) => item.id)).toEqual(["d", "a"]);
    expect(shownWaiting(items, null)).toBe(items);
  });
});

describe("pinned Work records (#301)", () => {
  it("normalizes and deduplicates claim and task pins and ignores invalid entries", () => {
    expect(
      normalizePinnedRecords([
        { kind: "claim", id: "c-1", label: "First claim" },
        { kind: "claim", id: "c-1", label: "Duplicate" },
        { kind: "task", id: " t-1 ", label: "Check proof" },
        { kind: "other", id: "x-1" },
        { kind: "task", id: "" },
        null,
      ]),
    ).toEqual([
      { kind: "claim", id: "c-1", label: "First claim" },
      { kind: "task", id: "t-1", label: "Check proof" },
    ]);
  });

  it("toggles pins without duplicating and keeps stored labels for missing records", () => {
    const withClaim = togglePinnedRecordList([], "claim", "c-1", "Lemma A");
    const withTask = togglePinnedRecordList(withClaim, "task", "t-1", "Review A");
    expect(withTask).toEqual([
      { kind: "task", id: "t-1", label: "Review A" },
      { kind: "claim", id: "c-1", label: "Lemma A" },
    ]);
    expect(togglePinnedRecordList(withTask, "claim", "c-1")).toEqual([{ kind: "task", id: "t-1", label: "Review A" }]);
  });
});
