import { useSyncExternalStore } from "react";

const arrows: Record<string, string> = {
  ArrowUp: "↑",
  ArrowDown: "↓",
  ArrowLeft: "←",
  ArrowRight: "→",
};

const macKeys: Record<string, string> = {
  Primary: "⌘",
  Meta: "⌘",
  Control: "⌃",
  Alt: "⌥",
  Shift: "⇧",
  Enter: "↵",
  Backspace: "⌫",
  Delete: "⌦",
  Tab: "⇥",
};

const keyNames: Record<string, string> = {
  Primary: "Ctrl",
  Control: "Ctrl",
  Escape: "Esc",
  Plus: "+",
  Minus: "−",
};

const paletteKey = "K";
const contextWithShift = "F10";

export const SHORTCUTS = {
  paletteKey,
  palette: `Primary+${paletteKey}`,
  sheet: "?",
  contextMenu: `Shift+${contextWithShift}`,
  contextWithShift,
  contextMenuKey: "ContextMenu",
  details: "I",
  atlas: "M",
  linkClaim: "L",
  arrows: ["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"],
  zoom: ["Plus", "Minus"],
  fit: "0",
  enter: "Enter",
  escape: "Escape",
} as const;

export const REBINDABLE_SHORTCUT_IDS = ["palette", "sheet", "details", "atlas", "linkClaim", "fit"] as const;
export type RebindableShortcutId = (typeof REBINDABLE_SHORTCUT_IDS)[number];
export type CustomShortcuts = Record<RebindableShortcutId, string>;

export const DEFAULT_CUSTOM_SHORTCUTS: CustomShortcuts = {
  palette: SHORTCUTS.palette,
  sheet: SHORTCUTS.sheet,
  details: SHORTCUTS.details,
  atlas: SHORTCUTS.atlas,
  linkClaim: SHORTCUTS.linkClaim,
  fit: SHORTCUTS.fit,
};

const STORAGE_KEY = "trellin.shortcuts";
const RESERVED_KEYS = new Set(["Escape", "Enter", "Tab", "Backspace", "Delete", "Meta", "Control", "Alt", "Shift"]);

type ShortcutsSnapshot = {
  bindings: CustomShortcuts;
  unsaved: boolean;
};

let snapshot: ShortcutsSnapshot = {
  bindings: { ...DEFAULT_CUSTOM_SHORTCUTS },
  unsaved: false,
};
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function publish(bindings: CustomShortcuts, unsaved: boolean) {
  snapshot = { bindings, unsaved };
  for (const listener of listeners) listener();
}

export function normalizeShortcutBinding(raw: string): string | null {
  const parts = raw
    .trim()
    .split("+")
    .map((part) => part.trim())
    .filter(Boolean);
  if (parts.length === 0 || parts.length > 3) return null;
  const key = parts[parts.length - 1]!;
  const mods = parts.slice(0, -1);
  if (RESERVED_KEYS.has(key)) return null;
  const normalizedKey = key.length === 1 ? key.toUpperCase() : key;
  if (!/^([A-Z0-9?/,.;'\-[\]\\=]|F([1-9]|1[0-2]))$/.test(normalizedKey)) return null;

  let primary = false;
  let alt = false;
  let shift = false;
  for (const mod of mods) {
    const lower = mod.toLowerCase();
    if (lower === "primary" || lower === "meta" || lower === "ctrl" || lower === "control" || lower === "cmd") {
      primary = true;
    } else if (lower === "alt" || lower === "option") {
      alt = true;
    } else if (lower === "shift") {
      shift = true;
    } else {
      return null;
    }
  }
  const out: string[] = [];
  if (primary) out.push("Primary");
  if (alt) out.push("Alt");
  if (shift && normalizedKey !== "?") out.push("Shift");
  out.push(normalizedKey);
  return out.join("+");
}

export function eventToShortcutBinding(
  event: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey">,
): string | null {
  const key = event.key;
  if (RESERVED_KEYS.has(key)) return null;
  const parts: string[] = [];
  if (event.metaKey || event.ctrlKey) parts.push("Primary");
  if (event.altKey) parts.push("Alt");
  if (event.shiftKey && key !== "?") parts.push("Shift");
  parts.push(key.length === 1 ? key.toUpperCase() : key);
  return normalizeShortcutBinding(parts.join("+"));
}

export function matchesShortcut(
  event: Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey">,
  binding: string,
): boolean {
  const normalized = normalizeShortcutBinding(binding);
  if (!normalized) return false;
  const parts = normalized.split("+");
  const expectedKey = parts[parts.length - 1]!;
  const needsPrimary = parts.includes("Primary");
  const needsAlt = parts.includes("Alt");
  const needsShift = parts.includes("Shift");
  const hasPrimary = Boolean(event.metaKey || event.ctrlKey);
  if (hasPrimary !== needsPrimary) return false;
  if (Boolean(event.altKey) !== needsAlt) return false;
  if (expectedKey !== "?" && Boolean(event.shiftKey) !== needsShift) return false;
  const actualKey = event.key.length === 1 ? event.key.toUpperCase() : event.key;
  return actualKey === expectedKey;
}

function isDefaultBindings(bindings: CustomShortcuts): boolean {
  return REBINDABLE_SHORTCUT_IDS.every((id) => bindings[id] === DEFAULT_CUSTOM_SHORTCUTS[id]);
}

function loadShortcuts(event?: StorageEvent) {
  let stored: string | null;
  try {
    const storage = window.localStorage;
    if (event && event.storageArea !== storage) return;
    stored = storage.getItem(STORAGE_KEY);
  } catch {
    if (!event) publish({ ...DEFAULT_CUSTOM_SHORTCUTS }, true);
    return;
  }
  let parsed: Partial<Record<RebindableShortcutId, unknown>> | null = null;
  try {
    parsed = stored ? (JSON.parse(stored) as Partial<Record<RebindableShortcutId, unknown>>) : null;
  } catch {
    parsed = null;
  }
  const next: CustomShortcuts = { ...DEFAULT_CUSTOM_SHORTCUTS };
  const used = new Set<string>();
  for (const id of REBINDABLE_SHORTCUT_IDS) {
    const candidate = typeof parsed?.[id] === "string" ? normalizeShortcutBinding(parsed[id] as string) : null;
    if (candidate && !used.has(candidate)) {
      next[id] = candidate;
      used.add(candidate);
    } else {
      used.add(next[id]);
    }
  }
  publish(next, false);
}

export function startShortcuts() {
  function sync(event: StorageEvent) {
    if (event.key === STORAGE_KEY || event.key === null) loadShortcuts(event);
  }
  loadShortcuts();
  window.addEventListener("storage", sync);
  return () => window.removeEventListener("storage", sync);
}

export function useShortcuts() {
  return useSyncExternalStore(subscribe, () => snapshot);
}

export function getShortcutBinding(id: RebindableShortcutId): string {
  return snapshot.bindings[id];
}

export type ShortcutUpdateResult =
  | { ok: true }
  | { ok: false; error: "invalid" | "conflict"; conflictId?: RebindableShortcutId };

export function setShortcutBinding(id: RebindableShortcutId, raw: string): ShortcutUpdateResult {
  const normalized = normalizeShortcutBinding(raw);
  if (!normalized) return { ok: false, error: "invalid" };
  for (const otherId of REBINDABLE_SHORTCUT_IDS) {
    if (otherId !== id && snapshot.bindings[otherId] === normalized) {
      return { ok: false, error: "conflict", conflictId: otherId };
    }
  }
  const next: CustomShortcuts = { ...snapshot.bindings, [id]: normalized };
  try {
    if (isDefaultBindings(next)) window.localStorage.removeItem(STORAGE_KEY);
    else window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
  } catch {
    publish(next, true);
    return { ok: true };
  }
  publish(next, false);
  return { ok: true };
}

export function resetShortcuts() {
  const next = { ...DEFAULT_CUSTOM_SHORTCUTS };
  try {
    window.localStorage.removeItem(STORAGE_KEY);
  } catch {
    publish(next, true);
    return;
  }
  publish(next, false);
}

export function isMacPlatform(platform = globalThis.navigator?.platform ?? "") {
  return /^Mac/i.test(platform);
}

/** Format a shortcut for display. Keyboard handlers and aria-keyshortcuts use the original key names. */
export function formatShortcut(shortcut: string, mac = isMacPlatform()): string {
  return shortcut
    .split("+")
    .map((key) => (mac ? macKeys[key] : undefined) ?? arrows[key] ?? keyNames[key] ?? key)
    .join(mac ? "" : "+");
}
