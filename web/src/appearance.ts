import { useSyncExternalStore } from "react";

export const THEMES = ["system", "light", "dark"] as const;
type Appearance = { theme: (typeof THEMES)[number]; reduceMotion: boolean };
export const DEFAULT_APPEARANCE: Appearance = { theme: "system", reduceMotion: false };
const KEY = "trellin.appearance";

// Keep the current choices even when storage is blocked or Settings is unmounted.
let current = { ...DEFAULT_APPEARANCE, unsaved: false };
const listeners = new Set<() => void>();

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

export function useAppearance() {
  return useSyncExternalStore(subscribe, () => current);
}

function publish(value: Appearance, unsaved: boolean) {
  current = { ...value, unsaved };
  for (const listener of listeners) listener();
}

function load(event?: StorageEvent) {
  let stored: string | null;
  try {
    const storage = window.localStorage;
    if (event && event.storageArea !== storage) return;
    stored = storage.getItem(KEY);
  } catch {
    if (!event) publish(DEFAULT_APPEARANCE, true);
    return;
  }
  let data: Partial<Appearance> | null;
  try {
    data = stored ? JSON.parse(stored) : null;
  } catch {
    data = null;
  }
  publish(
    {
      theme: data?.theme === "dark" || data?.theme === "light" ? data.theme : "system",
      reduceMotion: data?.reduceMotion === true,
    },
    false,
  );
}

export function setAppearance(changes: Partial<Appearance>) {
  const { theme, reduceMotion } = { ...current, ...changes };
  const next = { theme, reduceMotion };
  try {
    if (theme === "system" && !reduceMotion) window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, JSON.stringify(next));
  } catch {
    publish(next, true);
    return;
  }
  publish(next, false);
}

// Start before the first render, including while the Chinese catalog is loading.
export function startAppearance() {
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
  function apply() {
    const root = document.documentElement;
    root.dataset.theme = current.theme === "system" ? (dark.matches ? "dark" : "light") : current.theme;
    root.toggleAttribute("data-reduce-motion", current.reduceMotion || reduce.matches);
  }
  function sync(event: StorageEvent) {
    if (event.key === KEY || event.key === null) load(event);
  }

  const unsubscribe = subscribe(apply);
  load();
  dark.addEventListener("change", apply);
  reduce.addEventListener("change", apply);
  window.addEventListener("storage", sync);
  return () => {
    unsubscribe();
    dark.removeEventListener("change", apply);
    reduce.removeEventListener("change", apply);
    window.removeEventListener("storage", sync);
  };
}
