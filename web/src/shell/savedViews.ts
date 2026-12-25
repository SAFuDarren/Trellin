// SPDX-License-Identifier: Apache-2.0

export type SavedView<TState> = {
  id: string;
  name: string;
  pinned: boolean;
  state: TState;
};

export type SavedViewSection = "claims" | "agent-work";

export const SAVED_VIEWS_EVENT = "trellin:saved-views-change";
export const APPLY_SAVED_VIEW_EVENT = "trellin:apply-saved-view";
export const HIDDEN_BUILTIN_VIEWS_KEY = "trellin.work.panel.hidden-views";

export function savedViewsKey(section: SavedViewSection): string {
  return `trellin.saved-views.${section}`;
}

export function pendingSavedViewKey(section: SavedViewSection): string {
  return `trellin.pending-saved-view.${section}`;
}

function makeViewId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `view-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export function readSavedViews<TState>(section: SavedViewSection): SavedView<TState>[] {
  try {
    const raw = window.localStorage.getItem(savedViewsKey(section));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is SavedView<TState> =>
        Boolean(item) &&
        typeof item === "object" &&
        typeof item.id === "string" &&
        typeof item.name === "string" &&
        typeof item.pinned === "boolean" &&
        item.state !== undefined,
    );
  } catch {
    return [];
  }
}

export function writeSavedViews<TState>(section: SavedViewSection, views: SavedView<TState>[]): void {
  try {
    window.localStorage.setItem(savedViewsKey(section), JSON.stringify(views));
    window.dispatchEvent(new CustomEvent(SAVED_VIEWS_EVENT, { detail: { section } }));
  } catch {
    // View edits still apply in memory when storage is unavailable.
  }
}

export function createSavedView<TState>(name: string, state: TState): SavedView<TState> {
  return { id: makeViewId(), name: name.trim(), pinned: false, state };
}

export function renameSavedView<TState>(
  views: readonly SavedView<TState>[],
  id: string,
  name: string,
): SavedView<TState>[] {
  const trimmed = name.trim();
  if (!trimmed) return [...views];
  return views.map((view) => (view.id === id ? { ...view, name: trimmed } : view));
}

export function togglePinSavedView<TState>(views: readonly SavedView<TState>[], id: string): SavedView<TState>[] {
  return views.map((view) => (view.id === id ? { ...view, pinned: !view.pinned } : view));
}

export function moveSavedView<TState>(
  views: readonly SavedView<TState>[],
  id: string,
  direction: -1 | 1,
): SavedView<TState>[] {
  const index = views.findIndex((view) => view.id === id);
  const target = index + direction;
  if (index < 0 || target < 0 || target >= views.length) return [...views];
  const next = [...views];
  const [item] = next.splice(index, 1);
  next.splice(target, 0, item!);
  return next;
}

export function deleteSavedView<TState>(views: readonly SavedView<TState>[], id: string): SavedView<TState>[] {
  return views.filter((view) => view.id !== id);
}

/** Queue a saved view to be applied by its destination page (Claims or Agent work). */
export function requestSavedView(section: SavedViewSection, id: string): void {
  try {
    window.sessionStorage.setItem(pendingSavedViewKey(section), id);
  } catch {
    // Best-effort handoff for cross-page navigation.
  }
  window.dispatchEvent(new CustomEvent(APPLY_SAVED_VIEW_EVENT, { detail: { section, id } }));
}

export function consumePendingSavedView(section: SavedViewSection): string | null {
  try {
    const key = pendingSavedViewKey(section);
    const id = window.sessionStorage.getItem(key);
    if (id) window.sessionStorage.removeItem(key);
    return id;
  } catch {
    return null;
  }
}

export function readHiddenBuiltinViews(): string[] {
  try {
    const raw = window.localStorage.getItem(HIDDEN_BUILTIN_VIEWS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((item): item is string => typeof item === "string") : [];
  } catch {
    return [];
  }
}

export function writeHiddenBuiltinViews(hidden: readonly string[]): void {
  try {
    window.localStorage.setItem(HIDDEN_BUILTIN_VIEWS_KEY, JSON.stringify([...hidden]));
  } catch {
    // Preferences still apply in memory when storage is unavailable.
  }
}

export function readColumnWidths(widthKey: string): Record<string, number> {
  try {
    const raw = window.localStorage.getItem(`trellin.table-widths.${widthKey}`);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return {};
    const result: Record<string, number> = {};
    for (const [key, value] of Object.entries(parsed)) {
      if (typeof value === "number" && Number.isFinite(value) && value >= 80 && value <= 640) {
        result[key] = Math.round(value);
      }
    }
    return result;
  } catch {
    return {};
  }
}

export function writeColumnWidths(widthKey: string, widths: Record<string, number>): void {
  try {
    window.localStorage.setItem(`trellin.table-widths.${widthKey}`, JSON.stringify(widths));
  } catch {
    // Widths still apply in memory when storage is unavailable.
  }
}

export function clampColumnWidth(value: number): number {
  return Math.max(80, Math.min(640, Math.round(value)));
}
