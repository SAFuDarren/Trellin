// Per-project multi-tab navigation state with per-tab history, scroll retention, pinning, and deduplication (#246).

import { parseRoute, type Section } from "./route";

export type WorkbenchTab = {
  id: string;
  hash: string;
  title: string;
  pinned: boolean;
  history: string[];
  historyIndex: number;
  scrollTop: number;
};

export type WorkbenchTabsState = {
  tabs: WorkbenchTab[];
  activeId: string;
};

const STORAGE_PREFIX = "trellin.workbenchTabs.v1:";
const MAX_TABS = 24;
const MAX_HISTORY = 40;

export function normalizeTabHash(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed || trimmed === "#") return "#workbench";
  const withHash = trimmed.startsWith("#") ? trimmed : `#${trimmed}`;
  // Strip any transient session token fragment if ever present.
  if (withHash.startsWith("#session=")) return "#workbench";
  return withHash;
}

export function defaultTabTitle(hash: string, labels: Partial<Record<Section, string>> = {}): string {
  const { section, sub } = parseRoute(hash);
  const base = labels[section] ?? section;
  if (!sub) return base;
  const tail = sub.split("/").filter(Boolean).pop() ?? sub;
  const short = tail.length > 28 ? `${tail.slice(0, 27)}…` : tail;
  return `${base} · ${short}`;
}

function makeTab(hash: string, title: string, id = `tab-${crypto.randomUUID()}`): WorkbenchTab {
  const normalized = normalizeTabHash(hash);
  return {
    id,
    hash: normalized,
    title,
    pinned: false,
    history: [normalized],
    historyIndex: 0,
    scrollTop: 0,
  };
}

export function createInitialTabs(hash: string, title: string): WorkbenchTabsState {
  const first = makeTab(hash, title, "tab-initial");
  return { tabs: [first], activeId: first.id };
}

export function activeTab(state: WorkbenchTabsState): WorkbenchTab {
  return state.tabs.find((tab) => tab.id === state.activeId) ?? state.tabs[0]!;
}

export function canGoBack(state: WorkbenchTabsState): boolean {
  const current = activeTab(state);
  return current.historyIndex > 0;
}

export function canGoForward(state: WorkbenchTabsState): boolean {
  const current = activeTab(state);
  return current.historyIndex < current.history.length - 1;
}

/** Open a resource in a new tab, or focus the existing tab if already open in this project. */
export function openResourceTab(state: WorkbenchTabsState, rawHash: string, title: string): WorkbenchTabsState {
  const normalized = normalizeTabHash(rawHash);
  const existing = state.tabs.find((tab) => tab.hash === normalized);
  if (existing) {
    return { ...state, activeId: existing.id };
  }
  const nextTab = makeTab(normalized, title);
  let tabs = [...state.tabs, nextTab];
  if (tabs.length > MAX_TABS) {
    const removableIdx = tabs.findIndex((tab) => !tab.pinned && tab.id !== state.activeId);
    if (removableIdx >= 0) tabs = [...tabs.slice(0, removableIdx), ...tabs.slice(removableIdx + 1)];
  }
  return { tabs, activeId: nextTab.id };
}

/** Navigate inside the active tab, recording per-tab history unless the hash is unchanged. */
export function navigateActiveTab(state: WorkbenchTabsState, rawHash: string, title: string): WorkbenchTabsState {
  const normalized = normalizeTabHash(rawHash);
  const current = activeTab(state);
  if (current.hash === normalized) {
    if (current.title === title) return state;
    return {
      ...state,
      tabs: state.tabs.map((tab) => (tab.id === current.id ? { ...tab, title } : tab)),
    };
  }
  const truncated = current.history.slice(0, current.historyIndex + 1);
  const nextHistory = [...truncated, normalized].slice(-MAX_HISTORY);
  return {
    ...state,
    tabs: state.tabs.map((tab) =>
      tab.id === current.id
        ? {
            ...tab,
            hash: normalized,
            title,
            history: nextHistory,
            historyIndex: nextHistory.length - 1,
            scrollTop: 0,
          }
        : tab,
    ),
  };
}

export function stepTabHistory(state: WorkbenchTabsState, delta: -1 | 1): WorkbenchTabsState {
  const current = activeTab(state);
  const nextIndex = current.historyIndex + delta;
  if (nextIndex < 0 || nextIndex >= current.history.length) return state;
  const nextHash = current.history[nextIndex]!;
  return {
    ...state,
    tabs: state.tabs.map((tab) => (tab.id === current.id ? { ...tab, hash: nextHash, historyIndex: nextIndex } : tab)),
  };
}

export function updateTabScroll(state: WorkbenchTabsState, tabId: string, scrollTop: number): WorkbenchTabsState {
  const clamped = Math.max(0, Math.round(scrollTop));
  const target = state.tabs.find((tab) => tab.id === tabId);
  if (!target || target.scrollTop === clamped) return state;
  return {
    ...state,
    tabs: state.tabs.map((tab) => (tab.id === tabId ? { ...tab, scrollTop: clamped } : tab)),
  };
}

export function selectTab(state: WorkbenchTabsState, tabId: string): WorkbenchTabsState {
  if (!state.tabs.some((tab) => tab.id === tabId) || state.activeId === tabId) return state;
  return { ...state, activeId: tabId };
}

/** Select tab by 1-based shortcut index (⌘1–⌘8 select exact tab; ⌘9 selects last tab). */
export function selectTabByShortcut(state: WorkbenchTabsState, digit: number): WorkbenchTabsState {
  if (state.tabs.length === 0) return state;
  const target = digit === 9 ? state.tabs[state.tabs.length - 1] : state.tabs[digit - 1];
  return target ? selectTab(state, target.id) : state;
}

export function closeTab(state: WorkbenchTabsState, tabId: string): WorkbenchTabsState {
  if (state.tabs.length <= 1) return state;
  const index = state.tabs.findIndex((tab) => tab.id === tabId);
  if (index < 0) return state;
  const nextTabs = [...state.tabs.slice(0, index), ...state.tabs.slice(index + 1)];
  const nextActive = state.activeId === tabId ? nextTabs[Math.min(index, nextTabs.length - 1)]!.id : state.activeId;
  return { tabs: nextTabs, activeId: nextActive };
}

function sortPinnedFirst(tabs: WorkbenchTab[]): WorkbenchTab[] {
  return [...tabs.filter((tab) => tab.pinned), ...tabs.filter((tab) => !tab.pinned)];
}

export function togglePinTab(state: WorkbenchTabsState, tabId: string): WorkbenchTabsState {
  if (!state.tabs.some((tab) => tab.id === tabId)) return state;
  const toggled = state.tabs.map((tab) => (tab.id === tabId ? { ...tab, pinned: !tab.pinned } : tab));
  return { ...state, tabs: sortPinnedFirst(toggled) };
}

export function moveTab(state: WorkbenchTabsState, fromId: string, toId: string): WorkbenchTabsState {
  if (fromId === toId) return state;
  const fromIdx = state.tabs.findIndex((tab) => tab.id === fromId);
  const toIdx = state.tabs.findIndex((tab) => tab.id === toId);
  if (fromIdx < 0 || toIdx < 0) return state;
  const moving = state.tabs[fromIdx]!;
  const target = state.tabs[toIdx]!;
  // Keep pinned tabs grouped ahead of unpinned tabs.
  if (moving.pinned !== target.pinned) return state;
  const copy = [...state.tabs];
  copy.splice(fromIdx, 1);
  copy.splice(toIdx, 0, moving);
  return { ...state, tabs: copy };
}

export function reorderTabByOffset(state: WorkbenchTabsState, tabId: string, delta: -1 | 1): WorkbenchTabsState {
  const index = state.tabs.findIndex((tab) => tab.id === tabId);
  const target = state.tabs[index + delta];
  if (index < 0 || !target) return state;
  return moveTab(state, tabId, target.id);
}

export function loadProjectTabs(scope: string, fallbackHash: string, fallbackTitle: string): WorkbenchTabsState {
  try {
    const raw = window.localStorage.getItem(STORAGE_PREFIX + scope);
    const nativeBootstrap = (window as unknown as { trellinWorkbenchTabs?: Partial<WorkbenchTabsState> })
      .trellinWorkbenchTabs;
    const parsed = raw ? (JSON.parse(raw) as Partial<WorkbenchTabsState>) : nativeBootstrap;
    if (!parsed || !Array.isArray(parsed.tabs) || parsed.tabs.length === 0) {
      return createInitialTabs(fallbackHash, fallbackTitle);
    }
    const valid: WorkbenchTab[] = [];
    for (const item of parsed.tabs.slice(0, MAX_TABS)) {
      if (!item || typeof item.id !== "string" || typeof item.hash !== "string") continue;
      const hash = normalizeTabHash(item.hash);
      const history =
        Array.isArray(item.history) && item.history.length > 0
          ? item.history.filter((entry): entry is string => typeof entry === "string").map(normalizeTabHash)
          : [hash];
      const historyIndex =
        typeof item.historyIndex === "number" && item.historyIndex >= 0 && item.historyIndex < history.length
          ? item.historyIndex
          : history.length - 1;
      valid.push({
        id: item.id,
        hash: history[historyIndex] ?? hash,
        title: typeof item.title === "string" && item.title.trim() ? item.title : defaultTabTitle(hash),
        pinned: Boolean(item.pinned),
        history,
        historyIndex,
        scrollTop: typeof item.scrollTop === "number" && item.scrollTop >= 0 ? item.scrollTop : 0,
      });
    }
    if (valid.length === 0) return createInitialTabs(fallbackHash, fallbackTitle);
    const ordered = sortPinnedFirst(valid);
    const activeId =
      typeof parsed.activeId === "string" && ordered.some((tab) => tab.id === parsed.activeId)
        ? parsed.activeId
        : ordered[0]!.id;
    return { tabs: ordered, activeId };
  } catch {
    return createInitialTabs(fallbackHash, fallbackTitle);
  }
}

export function saveProjectTabs(scope: string, state: WorkbenchTabsState): void {
  try {
    window.localStorage.setItem(STORAGE_PREFIX + scope, JSON.stringify(state));
  } catch {
    // Storage quota or private browsing mode — keep in-memory state working cleanly.
  }
  try {
    const webkit = (
      window as unknown as { webkit?: { messageHandlers?: { trellinTabs?: { postMessage: (v: unknown) => void } } } }
    ).webkit;
    webkit?.messageHandlers?.trellinTabs?.postMessage({ scope, state });
  } catch {
    // Ignore outside desktop WKWebView.
  }
}
