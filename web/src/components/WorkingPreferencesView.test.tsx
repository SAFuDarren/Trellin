// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import "../i18n";
import { setLanguage } from "../i18n";
import type { WorkingPreference } from "../api/workingPreferences";
import { WorkingPreferencesView } from "./WorkingPreferencesView";

const WORKSPACE_ID = "11500000-0000-4000-8000-000000000001";
const THREAD_ID = "11500000-0000-4000-8000-000000000011";

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <WorkingPreferencesView session="fixture" />
    </QueryClientProvider>,
  );
}

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await setLanguage("en");
});

it("distinguishes stated and inferred preferences, supports edits, scope changes, toggles, and provenance links", async () => {
  let learningEnabled = true;
  let items: WorkingPreference[] = [
    {
      id: "11500000-0000-4000-8000-000000000101",
      revision: 1,
      scope: "global",
      workspace_id: null,
      kind: "explicit",
      category: "evidence",
      title: "Separate verified proofs from conjectures",
      instruction: "Always distinguish checked Lean receipts from guesses.",
      enabled: true,
      source_type: "manual",
      source_thread_id: null,
      source_thread_title: null,
      source_excerpt: null,
      created_at: "2026-08-10T09:00:00Z",
      updated_at: "2026-08-10T09:00:00Z",
    },
    {
      id: "11500000-0000-4000-8000-000000000102",
      revision: 1,
      scope: "project",
      workspace_id: WORKSPACE_ID,
      kind: "inferred",
      category: "questioning",
      title: "Check edge cases n = 1 first",
      instruction: "Please always check n = 1 before stating general bounds.",
      enabled: true,
      source_type: "conversation",
      source_thread_id: THREAD_ID,
      source_thread_title: "Spectral gap discussion",
      source_excerpt: "Please always check n = 1 before stating general bounds.",
      created_at: "2026-08-10T10:00:00Z",
      updated_at: "2026-08-10T10:00:00Z",
    },
  ];

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/working-preferences") {
      return Response.json({ workspace_id: WORKSPACE_ID, learning_enabled: learningEnabled, preferences: items });
    }
    if (url === "/api/working-preferences/save") {
      const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
      if (body.id) {
        items = items.map((item) =>
          item.id === body.id
            ? {
                ...item,
                revision: item.revision + 1,
                title: String(body.title),
                instruction: String(body.instruction),
                scope: body.scope as "project" | "global",
                kind: body.promote ? "explicit" : item.kind,
              }
            : item,
        );
        return Response.json({ preference: items.find((item) => item.id === body.id) });
      }
      const created: WorkingPreference = {
        id: "11500000-0000-4000-8000-000000000103",
        revision: 1,
        scope: body.scope as "project" | "global",
        workspace_id: body.scope === "project" ? WORKSPACE_ID : null,
        kind: "explicit",
        category: (body.category as WorkingPreference["category"]) ?? "workflow",
        title: String(body.title),
        instruction: String(body.instruction),
        enabled: true,
        source_type: "manual",
        source_thread_id: null,
        source_thread_title: null,
        source_excerpt: null,
        created_at: "2026-08-10T11:00:00Z",
        updated_at: "2026-08-10T11:00:00Z",
      };
      items = [created, ...items];
      return Response.json({ preference: created });
    }
    if (url === "/api/working-preferences/toggle") {
      const body = JSON.parse(String(init?.body)) as { id: string; enabled: boolean };
      items = items.map((item) => (item.id === body.id ? { ...item, enabled: body.enabled } : item));
      return Response.json({ preference: items.find((item) => item.id === body.id) });
    }
    if (url === "/api/working-preferences/learning") {
      const body = JSON.parse(String(init?.body)) as { learning_enabled: boolean };
      learningEnabled = body.learning_enabled;
      return Response.json({ workspace_id: WORKSPACE_ID, learning_enabled: learningEnabled });
    }
    if (url === "/api/working-preferences/delete") {
      const body = JSON.parse(String(init?.body)) as { id: string };
      items = items.filter((item) => item.id !== body.id);
      return Response.json({ deleted: true, id: body.id });
    }
    throw new Error(`Unexpected URL ${url}`);
  });
  vi.stubGlobal("fetch", fetchMock);

  renderView();
  await screen.findByText("Separate verified proofs from conjectures");
  expect(screen.getByText("Inferred pattern")).toBeTruthy();
  const sourceLink = screen.getByRole("link", { name: "Spectral gap discussion" });
  expect(sourceLink.getAttribute("href")).toBe(`#chat/${THREAD_ID}`);

  // Filter to Inferred only.
  fireEvent.click(screen.getByRole("tab", { name: "Inferred" }));
  expect(screen.queryByText("Separate verified proofs from conjectures")).toBeNull();
  expect(screen.getByText("Check edge cases n = 1 first")).toBeTruthy();

  // Promote inferred pattern to stated preference.
  fireEvent.click(screen.getByRole("button", { name: "Confirm as stated" }));
  await screen.findByText("Confirmed as a stated preference.");

  // Switch back to All and add a new stated preference.
  fireEvent.click(screen.getByRole("tab", { name: "All" }));
  fireEvent.click(screen.getByRole("button", { name: "Add preference" }));
  fireEvent.change(screen.getByLabelText("Short title"), { target: { value: "Concise tables" } });
  fireEvent.change(screen.getByLabelText("Preference rule"), { target: { value: "Summarize comparisons in tables." } });
  fireEvent.click(screen.getByRole("button", { name: "Save preference" }));
  await screen.findByText("Concise tables");

  // Pause learning opt-in.
  fireEvent.click(screen.getByRole("button", { name: "Learning on" }));
  await screen.findByRole("button", { name: "Learning paused" });
});

it("renders working preferences in Simplified Chinese", async () => {
  await setLanguage("zh-CN");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ workspace_id: WORKSPACE_ID, learning_enabled: true, preferences: [] })),
  );
  renderView();
  await waitFor(() => expect(screen.getByText("尚未保存任何工作偏好")).toBeTruthy());
  expect(screen.getByText("当前任务新指令优先于历史记忆")).toBeTruthy();
});
