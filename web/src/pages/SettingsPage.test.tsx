import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { ReleaseUpdates } from "../api/releaseUpdates";
import "../i18n";
import { resetShortcuts } from "../shortcuts";
import { SettingsPage } from "./SettingsPage";

const browserEntries = [
  "language",
  "appearance",
  "preferences",
  "profile",
  "layout",
  "shortcuts",
  "project-context",
  "workflow-defaults",
  "lean-setup",
];

afterEach(() => {
  cleanup();
  resetShortcuts();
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
  fireEvent.click(results.getByRole("checkbox", { name: "Higher contrast" }));
  fireEvent.click(results.getByRole("button", { name: "Large" }));
  expect(results.getByRole("radio", { name: "Dark", checked: true })).toBeTruthy();
  fireEvent.change(search, { target: { value: "" } });
  const section = within(screen.getByRole("region", { name: "Appearance" }));
  expect(section.getByRole("checkbox", { name: "Reduce motion", checked: true })).toBeTruthy();
  expect(section.getByRole("checkbox", { name: "Higher contrast", checked: true })).toBeTruthy();
  fireEvent.click(section.getByRole("button", { name: "Reset appearance" }));
  expect(section.getByRole("radio", { name: "System", checked: true })).toBeTruthy();
  expect(section.getByRole("checkbox", { name: "Reduce motion", checked: false })).toBeTruthy();
  expect(section.getByRole("checkbox", { name: "Higher contrast", checked: false })).toBeTruthy();
  expect(resetLayout).not.toHaveBeenCalled();
  expect(updates.submit).not.toHaveBeenCalled();
});

it("supports shortcut rebinding with restore defaults and previews disclosed Agent context", () => {
  const updates: ReleaseUpdates = { state: undefined, pending: undefined, error: false, submit: vi.fn() };
  render(
    <SettingsPage workspace="ws-test" sub="" onResetLayout={vi.fn()} onShowShortcuts={vi.fn()} updates={updates} />,
  );

  const shortcuts = within(screen.getByRole("region", { name: "Keyboard shortcuts" }));
  fireEvent.click(shortcuts.getByRole("button", { name: "Rebind Command palette" }));
  fireEvent.keyDown(window, { key: "p", metaKey: true });
  expect(shortcuts.getByText(/⌘P|Ctrl\+P/)).toBeTruthy();
  fireEvent.click(shortcuts.getByRole("button", { name: "Restore defaults" }));
  expect(shortcuts.getByText(/⌘K|Ctrl\+K/)).toBeTruthy();

  const projectSection = within(screen.getByRole("region", { name: "Project identity and Agent context" }));
  fireEvent.change(projectSection.getByLabelText("Shared research context for Agents"), {
    target: { value: "Keep existing KCF notation." },
  });
  fireEvent.click(projectSection.getByRole("button", { name: "Preview Agent context" }));
  const preview = projectSection.getByRole("region", { name: "Agent context preview" });
  expect(preview.textContent).toContain("Keep existing KCF notation.");
  expect(preview.textContent).toContain("Stays local only");
});
