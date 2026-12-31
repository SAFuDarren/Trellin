// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import {
  activeTab,
  canGoBack,
  canGoForward,
  closeTab,
  createInitialTabs,
  loadProjectTabs,
  moveTab,
  navigateActiveTab,
  openResourceTab,
  reorderTabByOffset,
  saveProjectTabs,
  selectTab,
  selectTabByShortcut,
  stepTabHistory,
  togglePinTab,
  updateTabScroll,
} from "./workbenchTabs";

describe("workbenchTabs (#246)", () => {
  beforeEach(() => {
    const backing = new Map<string, string>();
    Object.defineProperty(window, "localStorage", {
      configurable: true,
      value: {
        getItem: (key: string) => backing.get(key) ?? null,
        setItem: (key: string, value: string) => void backing.set(key, String(value)),
        removeItem: (key: string) => void backing.delete(key),
        clear: () => backing.clear(),
      },
    });
  });

  it("opens resources in tabs and focuses the existing tab on duplicate open", () => {
    let state = createInitialTabs("#workbench", "Workbench");
    state = openResourceTab(state, "#claims/c-1", "Claim 1");
    state = openResourceTab(state, "#review", "Review");
    expect(state.tabs).toHaveLength(3);
    const claimTabId = state.tabs[1]!.id;

    // Opening the exact same claim again focuses the existing tab instead of duplicating it.
    state = openResourceTab(state, "#claims/c-1", "Claim 1");
    expect(state.tabs).toHaveLength(3);
    expect(state.activeId).toBe(claimTabId);
  });

  it("maintains independent history and scroll positions per tab", () => {
    let state = createInitialTabs("#workbench", "Workbench");
    state = navigateActiveTab(state, "#claims", "Claims");
    state = updateTabScroll(state, state.activeId, 240);
    expect(canGoBack(state)).toBe(true);
    expect(canGoForward(state)).toBe(false);

    const firstId = state.activeId;
    state = openResourceTab(state, "#library", "Library");
    expect(canGoBack(state)).toBe(false);

    state = selectTab(state, firstId);
    expect(activeTab(state).scrollTop).toBe(240);
    state = stepTabHistory(state, -1);
    expect(activeTab(state).hash).toBe("#workbench");
    expect(canGoForward(state)).toBe(true);
    state = stepTabHistory(state, 1);
    expect(activeTab(state).hash).toBe("#claims");
  });

  it("supports pinning, reordering, shortcuts ⌘1-⌘9, closing, and per-project restore", () => {
    let state = createInitialTabs("#workbench", "Workbench");
    state = openResourceTab(state, "#review", "Review");
    state = openResourceTab(state, "#library", "Library");
    const reviewId = state.tabs[1]!.id;
    const libraryId = state.tabs[2]!.id;

    // Pinning moves the tab to the front of the bar.
    state = togglePinTab(state, libraryId);
    expect(state.tabs[0]!.id).toBe(libraryId);
    expect(state.tabs[0]!.pinned).toBe(true);

    // Reorder unpinned tabs.
    state = reorderTabByOffset(state, reviewId, -1);
    expect(state.tabs[1]!.id).toBe(reviewId);
    state = moveTab(state, reviewId, state.tabs[2]!.id);
    expect(state.tabs[2]!.id).toBe(reviewId);

    // Shortcut selection: 1 selects first, 9 selects last.
    state = selectTabByShortcut(state, 1);
    expect(state.activeId).toBe(libraryId);
    state = selectTabByShortcut(state, 9);
    expect(state.activeId).toBe(reviewId);

    // Persist and restore per project scope.
    saveProjectTabs("project-a", state);
    const restoredA = loadProjectTabs("project-a", "#workbench", "Workbench");
    const restoredB = loadProjectTabs("project-b", "#workbench", "Workbench");
    expect(restoredA.tabs.map((tab) => tab.hash)).toEqual(["#library", "#workbench", "#review"]);
    expect(restoredA.tabs[0]!.pinned).toBe(true);
    expect(restoredB.tabs).toHaveLength(1);

    // Close active tab selects adjacent tab.
    state = closeTab(state, reviewId);
    expect(state.tabs).toHaveLength(2);
    expect(state.activeId).toBe(state.tabs[1]!.id);
  });
});
