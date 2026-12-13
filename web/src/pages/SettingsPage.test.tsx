import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ReleaseUpdates } from "../api/releaseUpdates";
import "../i18n";
import { SettingsPage } from "./SettingsPage";

const browserEntries = ["language", "appearance", "layout", "shortcuts", "lean-setup"];

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([
  { environment: "browser", desktop: false, entries: browserEntries },
  {
    environment: "Mac app",
    desktop: true,
    entries: [...browserEntries, "open-folder", "library-location", "updates"],
  },
])("gives every $environment Settings entry a control on the page", ({ desktop, entries }) => {
  vi.stubGlobal("webkit", desktop ? { messageHandlers: { trellinProjects: { postMessage: vi.fn() } } } : undefined);
  const updates: ReleaseUpdates = {
    state: desktop
      ? { installed_version: "1.0.0", automatic: true, last_checked_at: null, status: "not_checked", available: null }
      : undefined,
    pending: undefined,
    error: false,
    submit: vi.fn(),
  };
  render(<SettingsPage sub="" onResetLayout={vi.fn()} onShowShortcuts={vi.fn()} updates={updates} />);

  const appearance = screen.getByRole("region", { name: "Appearance" });
  expect(appearance.textContent).toContain(
    desktop ? "Applies to this Mac window until you close it." : "Saved in this browser for this site.",
  );

  const navigation = screen.getByRole("navigation");
  const links = within(navigation).getAllByRole("link");
  expect(links.map((link) => link.getAttribute("href"))).toEqual(entries.map((id) => `#settings/${id}`));
  expect(
    [...document.querySelectorAll(".setting-item")].map((section) => section.getAttribute("aria-labelledby")),
  ).toEqual(entries.map((id) => `setting-${id}`));

  for (const link of links) {
    const section = screen.getByRole("region", { name: link.textContent?.trim() });
    const controls = [...within(section).queryAllByRole("button"), ...within(section).queryAllByRole("checkbox")];
    expect(controls.length).toBeGreaterThan(0);
    for (const destination of within(section).queryAllByRole("link")) {
      expect(destination.getAttribute("href")).toMatch(/^#settings(?:\/|$)/);
    }
  }
});

it("lets the user change appearance without leaving search results and reset only those choices", () => {
  const resetLayout = vi.fn();
  const updates: ReleaseUpdates = { state: undefined, pending: undefined, error: false, submit: vi.fn() };
  render(<SettingsPage sub="" onResetLayout={resetLayout} onShowShortcuts={vi.fn()} updates={updates} />);

  const search = screen.getByRole("searchbox");
  fireEvent.change(search, { target: { value: "dark theme" } });
  const results = within(screen.getByRole("list", { name: "Settings search results" }));
  fireEvent.click(results.getByRole("radio", { name: "Dark" }));
  fireEvent.click(results.getByRole("checkbox", { name: "Reduce motion" }));
  expect(results.getByRole("radio", { name: "Dark", checked: true })).toBeTruthy();
  fireEvent.change(search, { target: { value: "" } });
  const section = within(screen.getByRole("region", { name: "Appearance" }));
  expect(section.getByRole("checkbox", { checked: true })).toBeTruthy();
  fireEvent.click(section.getByRole("button", { name: "Reset appearance" }));
  expect(section.getByRole("radio", { name: "System", checked: true })).toBeTruthy();
  expect(section.getByRole("checkbox", { checked: false })).toBeTruthy();
  expect(resetLayout).not.toHaveBeenCalled();
  expect(updates.submit).not.toHaveBeenCalled();
});
