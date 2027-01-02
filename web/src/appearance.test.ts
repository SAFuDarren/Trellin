/// <reference types="vitest/jsdom" />
import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { DEFAULT_APPEARANCE, setAppearance, startAppearance, useAppearance } from "./appearance";

const key = "trellin.appearance";
const root = document.documentElement;
const dark = Object.assign(new EventTarget(), { matches: false });
const reduce = Object.assign(new EventTarget(), { matches: false });
let stop: () => void;

beforeEach(() => {
  // Node can expose its own disabled Web Storage globals. Use the browser fixture's storage.
  vi.stubGlobal("localStorage", jsdom.window.localStorage);
  vi.stubGlobal("sessionStorage", jsdom.window.sessionStorage);
  dark.matches = reduce.matches = false;
  vi.stubGlobal("matchMedia", (query: string) => (query.includes("color-scheme") ? dark : reduce));
});

afterEach(() => {
  cleanup();
  stop();
  vi.restoreAllMocks();
  window.localStorage.clear();
  vi.unstubAllGlobals();
  root.removeAttribute("data-theme");
  root.removeAttribute("data-reduce-motion");
  root.removeAttribute("data-font-size");
  root.removeAttribute("data-density");
  root.removeAttribute("data-contrast");
});

it("applies the saved theme before mounting and respects live system changes after reset", () => {
  localStorage.setItem(key, JSON.stringify({ theme: "dark", reduceMotion: false }));
  localStorage.setItem("unrelated", "keep");
  stop = startAppearance();
  expect(root.dataset.theme).toBe("dark");
  dark.dispatchEvent(new Event("change"));
  expect(root.dataset.theme).toBe("dark");

  setAppearance(DEFAULT_APPEARANCE);
  expect(root.dataset.theme).toBe("light");
  dark.matches = true;
  dark.dispatchEvent(new Event("change"));
  expect(root.dataset.theme).toBe("dark");
  expect(localStorage.getItem(key)).toBeNull();
  expect(localStorage.getItem("unrelated")).toBe("keep");
});

it("never overrides a system request to reduce motion or stores it as a user choice", () => {
  reduce.matches = true;
  stop = startAppearance();
  expect(root.hasAttribute("data-reduce-motion")).toBe(true);
  setAppearance({ theme: "light" });
  expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ theme: "light", reduceMotion: false });
  reduce.matches = false;
  reduce.dispatchEvent(new Event("change"));
  expect(root.hasAttribute("data-reduce-motion")).toBe(false);
  setAppearance({ reduceMotion: true });
  reduce.dispatchEvent(new Event("change"));
  expect(root.hasAttribute("data-reduce-motion")).toBe(true);
});

it.each(["bad json", "null", "[]", '{"theme":"blue","reduceMotion":"false"}'])(
  "ignores invalid preference values without rewriting %s",
  (raw) => {
    localStorage.setItem(key, raw);
    stop = startAppearance();
    expect(renderHook(useAppearance).result.current).toEqual({ ...DEFAULT_APPEARANCE, unsaved: false });
    expect(localStorage.getItem(key)).toBe(raw);
  },
);

it("synchronizes another tab's writes and clear without reacting to unrelated or session storage", () => {
  stop = startAppearance();
  const { result } = renderHook(useAppearance);
  function notify(storageArea: Storage, key: string | null) {
    act(() => {
      window.dispatchEvent(new StorageEvent("storage", { storageArea, key }));
    });
  }
  localStorage.setItem(key, JSON.stringify({ theme: "dark", reduceMotion: true }));
  notify(sessionStorage, key);
  notify(localStorage, "another-key");
  expect(root.dataset.theme).toBe("light");
  notify(localStorage, key);
  expect(root.dataset.theme).toBe("dark");
  expect(result.current.reduceMotion).toBe(true);
  localStorage.clear();
  notify(localStorage, null);
  expect(result.current).toEqual({ ...DEFAULT_APPEARANCE, unsaved: false });
  expect(root.dataset.theme).toBe("light");
});

it("keeps changes in memory on write and reset failures, and clears the warning after recovery", () => {
  stop = startAppearance();
  const { result } = renderHook(useAppearance);
  const blocked = () => {
    throw new DOMException("Blocked", "SecurityError");
  };
  vi.spyOn(Object.getPrototypeOf(localStorage), "setItem").mockImplementationOnce(blocked);
  act(() => setAppearance({ theme: "dark" }));
  expect(root.dataset.theme).toBe("dark");
  expect(result.current.unsaved).toBe(true);
  act(() => setAppearance({ reduceMotion: true }));
  expect(result.current.unsaved).toBe(false);
  expect(JSON.parse(localStorage.getItem(key)!)).toEqual({ theme: "dark", reduceMotion: true });
  vi.spyOn(Object.getPrototypeOf(localStorage), "removeItem").mockImplementationOnce(blocked);
  act(() => setAppearance(DEFAULT_APPEARANCE));
  expect(result.current).toEqual({ ...DEFAULT_APPEARANCE, unsaved: true });
  expect(root.dataset.theme).toBe("light");
  act(() => setAppearance(DEFAULT_APPEARANCE));
  expect(localStorage.getItem(key)).toBeNull();
  expect(result.current.unsaved).toBe(false);
});

it("applies font size, density, and higher contrast attributes and clears them on reset", () => {
  stop = startAppearance();
  setAppearance({ fontSize: "large", density: "compact", highContrast: true });
  expect(root.dataset.fontSize).toBe("large");
  expect(root.dataset.density).toBe("compact");
  expect(root.dataset.contrast).toBe("high");
  expect(JSON.parse(localStorage.getItem(key)!)).toEqual({
    theme: "system",
    reduceMotion: false,
    fontSize: "large",
    density: "compact",
    highContrast: true,
  });

  setAppearance(DEFAULT_APPEARANCE);
  expect(root.dataset.fontSize).toBeUndefined();
  expect(root.dataset.density).toBeUndefined();
  expect(root.dataset.contrast).toBeUndefined();
  expect(localStorage.getItem(key)).toBeNull();
});
