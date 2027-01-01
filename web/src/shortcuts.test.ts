// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  DEFAULT_CUSTOM_SHORTCUTS,
  eventToShortcutBinding,
  formatShortcut,
  getShortcutBinding,
  isMacPlatform,
  matchesShortcut,
  resetShortcuts,
  setShortcutBinding,
  startShortcuts,
} from "./shortcuts";

describe("platform shortcut display", () => {
  it.each(["MacIntel", "MacPPC"])("detects macOS from %s", (platform) => {
    expect(isMacPlatform(platform)).toBe(true);
  });
  it.each(["Win32", "Linux x86_64", "", "iPhone"])("keeps key names on %s", (platform) => {
    expect(isMacPlatform(platform)).toBe(false);
  });
  it.each([
    ["Alt+N", "⌥N", "Alt+N"],
    ["Primary+K", "⌘K", "Ctrl+K"],
    ["Shift+Primary+Enter", "⇧⌘↵", "Shift+Ctrl+Enter"],
    ["Control+ArrowDown", "⌃↓", "Ctrl+↓"],
    ["Shift+F10", "⇧F10", "Shift+F10"],
    ["Escape", "Esc", "Esc"],
    ["I", "I", "I"],
  ])("formats %s as %s or %s", (input, mac, other) => {
    expect(formatShortcut(input, true)).toBe(mac);
    expect(formatShortcut(input, false)).toBe(other);
  });
});

describe("custom shortcut rebinding", () => {
  let stop: () => void;

  beforeEach(() => {
    const store = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => void store.clear(),
    });
    stop = startShortcuts();
  });

  afterEach(() => {
    stop();
    resetShortcuts();
    vi.unstubAllGlobals();
  });

  it("rebinds shortcuts, prevents conflicts, matches events, and restores defaults", () => {
    expect(getShortcutBinding("palette")).toBe(DEFAULT_CUSTOM_SHORTCUTS.palette);
    expect(setShortcutBinding("palette", "Primary+P")).toEqual({ ok: true });
    expect(getShortcutBinding("palette")).toBe("Primary+P");

    // Reject duplicate binding with another action.
    expect(setShortcutBinding("details", "Primary+P")).toEqual({
      ok: false,
      error: "conflict",
      conflictId: "palette",
    });

    // Reject reserved keys.
    expect(setShortcutBinding("details", "Escape")).toEqual({ ok: false, error: "invalid" });

    // Match keyboard events against rebound shortcut.
    const event = { key: "p", metaKey: true, ctrlKey: false, altKey: false, shiftKey: false };
    expect(eventToShortcutBinding(event)).toBe("Primary+P");
    expect(matchesShortcut(event, getShortcutBinding("palette"))).toBe(true);
    expect(matchesShortcut({ ...event, key: "k" }, getShortcutBinding("palette"))).toBe(false);

    resetShortcuts();
    expect(getShortcutBinding("palette")).toBe(DEFAULT_CUSTOM_SHORTCUTS.palette);
  });
});
