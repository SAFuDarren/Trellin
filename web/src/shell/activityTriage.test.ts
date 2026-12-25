// SPDX-License-Identifier: Apache-2.0
import { beforeEach, describe, expect, it } from "vitest";
import {
  SNOOZE_HOUR_MS,
  activityTriageKey,
  archiveCompleted,
  archiveRead,
  archiveRows,
  countTriageViews,
  filterByTriage,
  isEffectiveSnoozed,
  isRowArchived,
  isRowRead,
  markAllRead,
  markRead,
  markUnread,
  readTriageState,
  snoozeRow,
  unarchiveRows,
  unsnoozeRow,
  writeTriageState,
} from "./activityTriage";
import type { ActivityState } from "./workspaceActivity";

const BASE_MS = Date.parse("2026-12-25T12:00:00Z");
const ROW_RUNNING = { id: "job:1", state: "running" as ActivityState, source: "job" as const };
const ROW_REVIEW = { id: "review:evidence:2", state: "review" as ActivityState, source: "review" as const };
const ROW_DONE = { id: "work:3", state: "completed" as ActivityState, source: "work" as const };
const ALL_ROWS = [ROW_RUNNING, ROW_REVIEW, ROW_DONE];

describe("activityTriage", () => {
  beforeEach(() => {
    const store = new Map<string, string>();
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      value: {
        getItem: (key: string) => store.get(key) ?? null,
        setItem: (key: string, value: string) => void store.set(key, String(value)),
        removeItem: (key: string) => void store.delete(key),
        clear: () => store.clear(),
      },
    });
  });

  it("persists triage state per workspace and ignores malformed records", () => {
    const state = markRead(archiveRows({}, [ROW_DONE.id]), [ROW_RUNNING.id]);
    writeTriageState("ws-a", state);
    expect(readTriageState("ws-a")).toEqual(state);
    expect(readTriageState("ws-b")).toEqual({});

    window.localStorage.setItem(activityTriageKey("ws-bad"), JSON.stringify({ broken: "yes", ok: { read: true } }));
    expect(readTriageState("ws-bad")).toEqual({ ok: { read: true } });

    window.localStorage.setItem(activityTriageKey("ws-corrupt"), "{not json");
    expect(readTriageState("ws-corrupt")).toEqual({});
  });

  it("toggles read/unread and archive/unarchive cleanly", () => {
    let state = markRead({}, [ROW_RUNNING.id]);
    expect(isRowRead(state, ROW_RUNNING.id)).toBe(true);
    expect(isRowRead(state, ROW_REVIEW.id)).toBe(false);

    state = markUnread(state, [ROW_RUNNING.id]);
    expect(isRowRead(state, ROW_RUNNING.id)).toBe(false);
    expect(state).toEqual({});

    state = archiveRows(state, [ROW_REVIEW.id]);
    expect(isRowArchived(state, ROW_REVIEW.id)).toBe(true);
    expect(isRowRead(state, ROW_REVIEW.id)).toBe(true);

    state = unarchiveRows(state, [ROW_REVIEW.id]);
    expect(isRowArchived(state, ROW_REVIEW.id)).toBe(false);
  });

  it("snoozes until deadline and wakes early when activity state changes", () => {
    const until = new Date(BASE_MS + SNOOZE_HOUR_MS).toISOString();
    let state = snoozeRow({}, ROW_RUNNING, until);

    expect(isEffectiveSnoozed(state, ROW_RUNNING, BASE_MS + 1000)).toBe(true);
    // Elapsed deadline wakes automatically.
    expect(isEffectiveSnoozed(state, ROW_RUNNING, BASE_MS + SNOOZE_HOUR_MS)).toBe(false);
    expect(isEffectiveSnoozed(state, ROW_RUNNING, BASE_MS + SNOOZE_HOUR_MS + 1)).toBe(false);
    // Any state transition wakes early even before deadline.
    expect(isEffectiveSnoozed(state, { ...ROW_RUNNING, state: "completed" }, BASE_MS + 1000)).toBe(false);
    expect(isEffectiveSnoozed(state, { ...ROW_RUNNING, state: "attention" }, BASE_MS + 1000)).toBe(false);

    state = unsnoozeRow(state, ROW_RUNNING.id);
    expect(isEffectiveSnoozed(state, ROW_RUNNING, BASE_MS + 1000)).toBe(false);
  });

  it("supports bulk markAllRead, archiveRead, and archiveCompleted without touching snoozed rows", () => {
    const until = new Date(BASE_MS + SNOOZE_HOUR_MS).toISOString();
    let state = snoozeRow({}, ROW_RUNNING, until);
    state = markRead(state, [ROW_RUNNING.id, ROW_REVIEW.id]);

    const afterArchiveRead = archiveRead(state, ALL_ROWS, BASE_MS + 1000);
    expect(isRowArchived(afterArchiveRead, ROW_REVIEW.id)).toBe(true);
    // Snoozed row stays snoozed (not archived by archiveRead).
    expect(isRowArchived(afterArchiveRead, ROW_RUNNING.id)).toBe(false);
    expect(isRowArchived(afterArchiveRead, ROW_DONE.id)).toBe(false);

    const afterArchiveCompleted = archiveCompleted(afterArchiveRead, ALL_ROWS);
    expect(isRowArchived(afterArchiveCompleted, ROW_DONE.id)).toBe(true);

    const afterAllRead = markAllRead({}, ALL_ROWS);
    expect(ALL_ROWS.every((row) => isRowRead(afterAllRead, row.id))).toBe(true);
  });

  it("counts views and filters by triage view and source", () => {
    const until = new Date(BASE_MS + SNOOZE_HOUR_MS).toISOString();
    let state = snoozeRow({}, ROW_RUNNING, until);
    state = archiveRows(state, [ROW_DONE.id]);

    expect(countTriageViews(ALL_ROWS, state, BASE_MS + 1000)).toEqual({
      active: 1,
      unread: 1,
      snoozed: 1,
      archived: 1,
    });
    expect(filterByTriage(ALL_ROWS, state, "active", "all", BASE_MS + 1000)).toEqual([ROW_REVIEW]);
    expect(filterByTriage(ALL_ROWS, state, "active", "job", BASE_MS + 1000)).toEqual([]);
    expect(filterByTriage(ALL_ROWS, state, "snoozed", "job", BASE_MS + 1000)).toEqual([ROW_RUNNING]);
    expect(filterByTriage(ALL_ROWS, state, "archived", "work", BASE_MS + 1000)).toEqual([ROW_DONE]);

    // After snooze expires, running row returns to active + unread.
    expect(countTriageViews(ALL_ROWS, state, BASE_MS + SNOOZE_HOUR_MS + 1000)).toEqual({
      active: 2,
      unread: 2,
      snoozed: 0,
      archived: 1,
    });
  });
});
