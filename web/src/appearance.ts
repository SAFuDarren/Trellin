import { useSyncExternalStore } from "react";

export const THEMES = ["system", "light", "dark"] as const;
export const FONT_SIZES = ["small", "default", "large"] as const;
export const DENSITIES = ["compact", "comfortable", "spacious"] as const;

export type ThemeChoice = (typeof THEMES)[number];
export type FontSizeChoice = (typeof FONT_SIZES)[number];
export type DensityChoice = (typeof DENSITIES)[number];

export type Appearance = {
  theme: ThemeChoice;
  reduceMotion: boolean;
  fontSize: FontSizeChoice;
  density: DensityChoice;
  highContrast: boolean;
};

export const DEFAULT_APPEARANCE: Appearance = {
  theme: "system",
  reduceMotion: false,
  fontSize: "default",
  density: "comfortable",
  highContrast: false,
};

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

function isDefault(value: Appearance): boolean {
  return (
    value.theme === DEFAULT_APPEARANCE.theme &&
    value.reduceMotion === DEFAULT_APPEARANCE.reduceMotion &&
    value.fontSize === DEFAULT_APPEARANCE.fontSize &&
    value.density === DEFAULT_APPEARANCE.density &&
    value.highContrast === DEFAULT_APPEARANCE.highContrast
  );
}

function serializeAppearance(value: Appearance): Record<string, unknown> {
  const payload: Record<string, unknown> = {
    theme: value.theme,
    reduceMotion: value.reduceMotion,
  };
  if (value.fontSize !== DEFAULT_APPEARANCE.fontSize) payload.fontSize = value.fontSize;
  if (value.density !== DEFAULT_APPEARANCE.density) payload.density = value.density;
  if (value.highContrast) payload.highContrast = true;
  return payload;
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
    data = stored ? (JSON.parse(stored) as Partial<Appearance>) : null;
  } catch {
    data = null;
  }
  publish(
    {
      theme: data?.theme === "dark" || data?.theme === "light" ? data.theme : "system",
      reduceMotion: data?.reduceMotion === true,
      fontSize: data?.fontSize === "small" || data?.fontSize === "large" ? data.fontSize : "default",
      density: data?.density === "compact" || data?.density === "spacious" ? data.density : "comfortable",
      highContrast: data?.highContrast === true,
    },
    false,
  );
}

export function setAppearance(changes: Partial<Appearance>) {
  const next: Appearance = { ...current, ...changes };
  try {
    if (isDefault(next)) window.localStorage.removeItem(KEY);
    else window.localStorage.setItem(KEY, JSON.stringify(serializeAppearance(next)));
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
    if (current.fontSize === "default") delete root.dataset.fontSize;
    else root.dataset.fontSize = current.fontSize;
    if (current.density === "comfortable") delete root.dataset.density;
    else root.dataset.density = current.density;
    if (current.highContrast) root.dataset.contrast = "high";
    else delete root.dataset.contrast;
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
