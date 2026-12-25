// SPDX-License-Identifier: Apache-2.0
import type { ActivityRow, ActivityState } from "./workspaceActivity";

export const TRIAGE_VIEWS = ["active", "unread", "snoozed", "archived"] as const;
export type TriageView = (typeof TRIAGE_VIEWS)[number];

export const ACTIVITY_SOURCES = ["job", "work", "chat", "review"] as const;
export type ActivitySource = (typeof ACTIVITY_SOURCES)[number];

export type TriageRecord = {
  read?: boolean;
  archived?: boolean;
  snoozedUntil?: string;
  snoozedState?: ActivityState;
};

export type TriageMap = Record<string, TriageRecord>;

export const SNOOZE_HOUR_MS = 60 * 60 * 1000;
export const SNOOZE_DAY_MS = 24 * SNOOZE_HOUR_MS;
export const ACTIVITY_TRIAGE_EVENT = "trellin:activity-triage-change";

const VALID_STATES = new Set<string>(["running", "queued", "review", "attention", "completed"]);

export function activityTriageKey(workspace: string): string {
  return `trellin.activity.triage.v1.${workspace}`;
}

export function readTriageState(workspace: string): TriageMap {
  if (!workspace) return {};
  try {
    const raw = window.localStorage.getItem(activityTriageKey(workspace));
    if (!raw) return {};
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const result: TriageMap = {};
    for (const [id, entry] of Object.entries(parsed)) {
      if (!entry || typeof entry !== "object" || Array.isArray(entry)) continue;
      const candidate = entry as Record<string, unknown>;
      const record: TriageRecord = {};
      if (typeof candidate.read === "boolean") record.read = candidate.read;
      if (typeof candidate.archived === "boolean") record.archived = candidate.archived;
      if (typeof candidate.snoozedUntil === "string" && Number.isFinite(Date.parse(candidate.snoozedUntil))) {
        record.snoozedUntil = candidate.snoozedUntil;
      }
      if (typeof candidate.snoozedState === "string" && VALID_STATES.has(candidate.snoozedState)) {
        record.snoozedState = candidate.snoozedState as ActivityState;
      }
      if (Object.keys(record).length > 0) result[id] = record;
    }
    return result;
  } catch {
    return {};
  }
}

export function writeTriageState(workspace: string, map: TriageMap): void {
  if (!workspace) return;
  try {
    window.localStorage.setItem(activityTriageKey(workspace), JSON.stringify(map));
    window.dispatchEvent(new CustomEvent(ACTIVITY_TRIAGE_EVENT, { detail: { workspace } }));
  } catch {
    // Triage changes remain active in memory when storage is unavailable.
  }
}

export function isRowRead(map: TriageMap, id: string): boolean {
  return Boolean(map[id]?.read);
}

export function isRowArchived(map: TriageMap, id: string): boolean {
  return Boolean(map[id]?.archived);
}

/**
 * A snoozed row stays hidden only until its deadline passes OR its activity state changes.
 * Any state transition (e.g. running -> completed or failed) wakes the row automatically.
 */
export function isEffectiveSnoozed(map: TriageMap, row: Pick<ActivityRow, "id" | "state">, nowMs: number): boolean {
  const record = map[row.id];
  if (!record || record.archived || !record.snoozedUntil || !record.snoozedState) return false;
  if (record.snoozedState !== row.state) return false;
  const until = Date.parse(record.snoozedUntil);
  return Number.isFinite(until) && until > nowMs;
}

function updateRecord(map: TriageMap, id: string, patch: Partial<TriageRecord>): TriageMap {
  const next: TriageRecord = { ...map[id], ...patch };
  if (!next.read) delete next.read;
  if (!next.archived) delete next.archived;
  if (!next.snoozedUntil) {
    delete next.snoozedUntil;
    delete next.snoozedState;
  }
  const copy: TriageMap = { ...map };
  if (Object.keys(next).length === 0) delete copy[id];
  else copy[id] = next;
  return copy;
}

export function markRead(map: TriageMap, ids: readonly string[]): TriageMap {
  let next = map;
  for (const id of ids) next = updateRecord(next, id, { read: true });
  return next;
}

export function markUnread(map: TriageMap, ids: readonly string[]): TriageMap {
  let next = map;
  for (const id of ids) next = updateRecord(next, id, { read: false });
  return next;
}

export function archiveRows(map: TriageMap, ids: readonly string[]): TriageMap {
  let next = map;
  for (const id of ids) {
    next = updateRecord(next, id, {
      archived: true,
      read: true,
      snoozedUntil: undefined,
      snoozedState: undefined,
    });
  }
  return next;
}

export function unarchiveRows(map: TriageMap, ids: readonly string[]): TriageMap {
  let next = map;
  for (const id of ids) next = updateRecord(next, id, { archived: false });
  return next;
}

export function snoozeRow(map: TriageMap, row: Pick<ActivityRow, "id" | "state">, untilIso: string): TriageMap {
  return updateRecord(map, row.id, {
    archived: false,
    snoozedUntil: untilIso,
    snoozedState: row.state,
  });
}

export function unsnoozeRow(map: TriageMap, id: string): TriageMap {
  return updateRecord(map, id, { snoozedUntil: undefined, snoozedState: undefined });
}

export function markAllRead(map: TriageMap, rows: readonly Pick<ActivityRow, "id">[]): TriageMap {
  return markRead(
    map,
    rows.map((row) => row.id),
  );
}

export function archiveRead(
  map: TriageMap,
  rows: readonly Pick<ActivityRow, "id" | "state">[],
  nowMs: number,
): TriageMap {
  const ids = rows
    .filter((row) => !isRowArchived(map, row.id) && !isEffectiveSnoozed(map, row, nowMs) && isRowRead(map, row.id))
    .map((row) => row.id);
  return archiveRows(map, ids);
}

export function archiveCompleted(map: TriageMap, rows: readonly Pick<ActivityRow, "id" | "state">[]): TriageMap {
  const ids = rows.filter((row) => row.state === "completed" && !isRowArchived(map, row.id)).map((row) => row.id);
  return archiveRows(map, ids);
}

export function countTriageViews(
  rows: readonly Pick<ActivityRow, "id" | "state">[],
  map: TriageMap,
  nowMs: number,
): Record<TriageView, number> {
  const counts: Record<TriageView, number> = { active: 0, unread: 0, snoozed: 0, archived: 0 };
  for (const row of rows) {
    if (isRowArchived(map, row.id)) {
      counts.archived++;
    } else if (isEffectiveSnoozed(map, row, nowMs)) {
      counts.snoozed++;
    } else {
      counts.active++;
      if (!isRowRead(map, row.id)) counts.unread++;
    }
  }
  return counts;
}

export function filterByTriage<T extends Pick<ActivityRow, "id" | "state" | "source">>(
  rows: readonly T[],
  map: TriageMap,
  view: TriageView,
  sourceFilter: ActivitySource | "all",
  nowMs: number,
): T[] {
  return rows.filter((row) => {
    if (sourceFilter !== "all" && row.source !== sourceFilter) return false;
    const archived = isRowArchived(map, row.id);
    if (view === "archived") return archived;
    if (archived) return false;
    const snoozed = isEffectiveSnoozed(map, row, nowMs);
    if (view === "snoozed") return snoozed;
    if (snoozed) return false;
    if (view === "unread") return !isRowRead(map, row.id);
    return true;
  });
}
