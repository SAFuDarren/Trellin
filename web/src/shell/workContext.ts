// #326: what the Work panel and the side panel share — items waiting for you, claim views, pins and the open item.
import { createContext, useCallback, useContext, useEffect, useState } from "react";
import { canManageAgentWork } from "../api/agentWork";
import type { TeamAgent } from "../api/teamAgents";
import type { ActivityRow } from "./workspaceActivity";

export type WaitingKind = "review" | "confirm" | "question" | "failed" | "delivery";
export type WaitingItem = { id: string; kind: WaitingKind; row: ActivityRow; claimId?: string | null };

const FAILED_JOBS = new Set(["failed", "lease_expired"]);
const WORK_NEEDS_YOU = new Set(["delivered", "blocked", "failed", "interrupted"]);

/** A record that needs the researcher: a review or question, a failed run, or an Agent delivery to decide. */
export function waitingKind(row: ActivityRow): WaitingKind | null {
  if (row.source === "review") {
    if (row.state === "review") return "review";
    // #340: a scope, statement or source to confirm is not a question to answer.
    return row.item.kind.startsWith("confirm_") ? "confirm" : "question";
  }
  if (row.source === "job") return FAILED_JOBS.has(row.job.state) ? "failed" : null;
  if (row.source === "work") {
    if (!canManageAgentWork(row.task) || !WORK_NEEDS_YOU.has(row.task.status)) return null;
    return row.task.status === "delivered" ? "delivery" : "failed";
  }
  return null;
}

/** Waiting records, newest first, leaving out what the Inbox has archived. */
export function waitingItems(rows: readonly ActivityRow[], archived: ReadonlySet<string> = new Set()): WaitingItem[] {
  return rows
    .filter((row) => !archived.has(row.id))
    .map((row) => ({ row, kind: waitingKind(row) }))
    .filter((entry): entry is { row: ActivityRow; kind: WaitingKind } => entry.kind !== null)
    .sort((a, b) => (b.row.time?.at ?? "").localeCompare(a.row.time?.at ?? ""))
    .map(({ row, kind }) => ({ id: row.id, kind, row, claimId: row.claimId }));
}

/** The kinds present in the waiting list, in a fixed order, with how many of each. */
export const WAITING_KINDS: readonly WaitingKind[] = ["review", "confirm", "question", "failed", "delivery"];

export function waitingKindCounts(items: readonly WaitingItem[]): { kind: WaitingKind; count: number }[] {
  return WAITING_KINDS.map((kind) => ({ kind, count: items.filter((item) => item.kind === kind).length })).filter(
    ({ count }) => count > 0,
  );
}

export function shownWaiting(items: WaitingItem[], kind: WaitingKind | null): WaitingItem[] {
  return kind ? items.filter((item) => item.kind === kind) : items;
}

/** Leave the keyboard to an active editor, menu or dialog. */
export function canNavigateWork(event: KeyboardEvent) {
  if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return false;
  if (
    event.target instanceof HTMLElement &&
    event.target.closest(
      "input, textarea, select, [contenteditable]:not([contenteditable=false]), [role=textbox], .agent-dock-panel",
    )
  )
    return false;
  return !document.querySelector(".floating-popover, dialog[open]");
}

export type PeekTarget =
  | { kind: "waiting"; id: string; index: number }
  | { kind: "claim"; id: string; order: string[] };

/**
 * The item a side panel shows. A decided item leaves the waiting list, so the panel shows the one that took its
 * place: deciding an item moves on to the next without another step.
 */
export function resolveWaiting(items: readonly WaitingItem[], target: { id: string; index: number }) {
  const found = items.findIndex((item) => item.id === target.id);
  const index = found >= 0 ? found : Math.min(target.index, items.length - 1);
  return index >= 0 ? { item: items[index]!, index } : null;
}

export function stepTarget(target: PeekTarget, items: readonly WaitingItem[], step: 1 | -1): PeekTarget | null {
  if (target.kind === "waiting") {
    const current = resolveWaiting(items, target);
    if (!current) return null;
    const next = items[current.index + step];
    return next ? { kind: "waiting", id: next.id, index: current.index + step } : null;
  }
  const index = target.order.indexOf(target.id);
  const next = target.order[index + step];
  return next ? { ...target, id: next } : null;
}

export type PinnedRecordKind = "claim" | "task";
export type PinnedWorkRecord = { kind: PinnedRecordKind; id: string; label?: string };

const PIN_KEY_PREFIX = "trellin.work.pinned.v2.";
const MAX_PINS = 50;

type DesktopPinsWindow = Window & {
  trellinWorkPins?: unknown;
  webkit?: { messageHandlers?: { trellinWorkPins?: { postMessage: (pins: PinnedWorkRecord[]) => void } } };
};

export function pinKey(kind: PinnedRecordKind, id: string): string {
  return `${kind}:${id}`;
}

function pinStorageKey(scope: string): string {
  return `${PIN_KEY_PREFIX}${encodeURIComponent(scope)}`;
}

export function normalizePinnedRecords(value: unknown): PinnedWorkRecord[] {
  if (!Array.isArray(value)) return [];
  const seen = new Set<string>();
  const result: PinnedWorkRecord[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
    const candidate = entry as Partial<PinnedWorkRecord>;
    if ((candidate.kind !== "claim" && candidate.kind !== "task") || typeof candidate.id !== "string") continue;
    const id = candidate.id.trim();
    if (!id || id.length > 128) continue;
    const key = pinKey(candidate.kind, id);
    if (seen.has(key)) continue;
    seen.add(key);
    const label = typeof candidate.label === "string" ? candidate.label.trim().slice(0, 200) : "";
    result.push(label ? { kind: candidate.kind, id, label } : { kind: candidate.kind, id });
    if (result.length >= MAX_PINS) break;
  }
  return result;
}

function loadPinnedRecords(scope: string): PinnedWorkRecord[] {
  let saved: PinnedWorkRecord[] = [];
  try {
    const raw = window.localStorage.getItem(pinStorageKey(scope));
    if (raw) saved = normalizePinnedRecords(JSON.parse(raw));
  } catch {
    saved = [];
  }
  const desktop = window as DesktopPinsWindow;
  if (desktop.webkit?.messageHandlers?.trellinWorkPins) {
    // Native WKWebView uses a non-persistent data store, so restore per-project pins from the host (#301).
    const native = normalizePinnedRecords(desktop.trellinWorkPins);
    if (native.length) return native;
  }
  return saved;
}

function savePinnedRecords(scope: string, pins: PinnedWorkRecord[]): void {
  try {
    window.localStorage.setItem(pinStorageKey(scope), JSON.stringify(pins));
  } catch {
    // Pinning still applies to this window.
  }
  const desktop = window as DesktopPinsWindow;
  const bridge = desktop.webkit?.messageHandlers?.trellinWorkPins;
  if (bridge) {
    desktop.trellinWorkPins = pins;
    bridge.postMessage(pins);
  }
}

export function togglePinnedRecordList(
  current: readonly PinnedWorkRecord[],
  kind: PinnedRecordKind,
  id: string,
  label?: string | null,
): PinnedWorkRecord[] {
  const key = pinKey(kind, id);
  if (current.some((entry) => pinKey(entry.kind, entry.id) === key)) {
    return current.filter((entry) => pinKey(entry.kind, entry.id) !== key);
  }
  const trimmed = label?.trim().slice(0, 200);
  const next: PinnedWorkRecord = trimmed ? { kind, id, label: trimmed } : { kind, id };
  return [next, ...current].slice(0, MAX_PINS);
}

/** Claims and Agent tasks pinned for quick return, strictly scoped to the active project (#301). */
export function usePinnedWork(scope: string) {
  const [state, setState] = useState<{ scope: string; pins: PinnedWorkRecord[] }>(() => ({
    scope,
    pins: loadPinnedRecords(scope),
  }));
  useEffect(() => {
    setState((current) => (current.scope === scope ? current : { scope, pins: loadPinnedRecords(scope) }));
  }, [scope]);
  const pins = state.scope === scope ? state.pins : loadPinnedRecords(scope);
  const toggle = useCallback(
    (kind: PinnedRecordKind, id: string, label?: string | null) => {
      setState((current) => {
        const base = current.scope === scope ? current.pins : loadPinnedRecords(scope);
        const next = togglePinnedRecordList(base, kind, id, label);
        savePinnedRecords(scope, next);
        return { scope, pins: next };
      });
    },
    [scope],
  );
  return [pins, toggle] as const;
}

export type WorkView = { key: string; href: string; count: number };
export type WorkClaim = { id: string; title: string | null; code: string };
export type WorkPinnedItem = {
  kind: PinnedRecordKind;
  id: string;
  title: string | null;
  code?: string;
  status: string;
  missing: boolean;
  inWaiting: boolean;
  href?: string;
};

type WaitingRead = {
  isPending: boolean;
  isError: boolean;
  isFetching: boolean;
  error: Error | null;
  refetch: () => Promise<unknown>;
};

// A conversation can appear in Activity but never contributes to Needs you.
export function waitingReadStatus(reviews: WaitingRead, jobs: WaitingRead, tasks: WaitingRead, available?: boolean) {
  const sources = { reviews, jobs, tasks };
  const failures = (Object.keys(sources) as (keyof typeof sources)[]).filter(
    (key) => sources[key].isError || (key === "tasks" && available === false),
  );
  if (!failures.length && !Object.values(sources).some((read) => read.isPending)) return null;
  return {
    failures: failures.map((key) => ({
      reason: key === "tasks" && !tasks.isError && available === false ? "upgrade" : key,
      error: sources[key].error,
    })),
    retrying: failures.some((key) => sources[key].isFetching),
    retry: () => {
      for (const key of failures) void sources[key].refetch();
    },
  };
}

export type WorkContextValue = {
  waitingStatus: ReturnType<typeof waitingReadStatus>;
  agents: ReadonlyMap<string, TeamAgent>;
  /** #345: everything waiting for the researcher. Every count of waiting items reads this list. */
  waiting: WaitingItem[];
  /** The kind the Needs you list is narrowed to, or null for all. */
  waitingFilter: WaitingKind | null;
  setWaitingFilter: (kind: WaitingKind | null) => void;
  /** The waiting items the panel lists and the floating window steps through. */
  shown: WaitingItem[];
  views: WorkView[];
  pinned: WorkPinnedItem[];
  isPinned: (claimId: string) => boolean;
  togglePin: (claimId: string, label?: string | null) => void;
  isRecordPinned: (kind: PinnedRecordKind, id: string) => boolean;
  toggleRecordPin: (kind: PinnedRecordKind, id: string, label?: string | null) => void;
  peek: PeekTarget | null;
  setPeek: (target: PeekTarget | null) => void;
  /** The side panel's content, built by the shell, which owns the data it needs. */
  renderPeek: () => React.ReactNode;
};

export const WorkContext = createContext<WorkContextValue | null>(null);

export function useWork() {
  return useContext(WorkContext);
}
