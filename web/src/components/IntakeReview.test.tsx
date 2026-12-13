import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { InboxItem } from "../api/sections";
import "../i18n";
import en from "../i18n/en.json";
import { IntakeReview, type IntakeDetail } from "./IntakeReview";

const labels = en.intakeFidelity;
const id = "2537f577-8dc5-4714-a977-8f489373ad5c";
const model = "synthetic-review:latest";
const entry: InboxItem = {
  kind: "confirm_intake",
  item_id: id,
  claim_id: null,
  claim_title: null,
  waiting_since: "2026-11-25T08:59:00Z",
  question: "",
  detail: null,
  priority: 2,
};
const theorem = {
  id: "i1",
  kind: "theorem",
  natural: "Nonzero natural numbers satisfy the sum law.",
  formal: { lean: { proposition: "∀ n : Nat, n + 0 = n" } },
  status: "confirm_scope",
  requires_decision: true,
};
const draft: IntakeDetail = {
  id,
  sha256: "a".repeat(64),
  title: "Synthetic scope",
  domain: "lean-core",
  objective: "Check the sum law",
  sensitivity: "restricted",
  status: "pending",
  claim_id: null,
  target: null,
  outstanding_count: 1,
  reused_count: 0,
  items: [theorem],
  source_fidelity: { max_definitions: 4, items: { i1: [] } },
};
const result = {
  id,
  sha256: draft.sha256,
  item_id: theorem.id,
  model,
  definition_ids: [],
  kind: "suggestion",
  source_quote: theorem.natural,
  read_back: { premises: [], quantifiers: [], definitions: [], conclusion: "Unique delayed result" },
  comparison: { status: "uncertain", reason: "Fixture reason", findings: [] },
};

function setup() {
  const queries = new QueryClient();
  const review = (session: string) => (
    <QueryClientProvider client={queries}>
      <IntakeReview session={session} item={entry} signer="Researcher" onDecided={vi.fn()} onOpen={vi.fn()} />
    </QueryClientProvider>
  );
  return { ...render(review("first")), review, queries };
}

async function expand() {
  const summary = await screen.findByText(labels.title);
  const panel = summary.closest("details")!;
  panel.open = true;
  fireEvent(panel, new Event("toggle"));
}

afterEach(() => vi.unstubAllGlobals());

it("keeps manual decisions available when the local model list is empty", async () => {
  const fetch = vi.fn<typeof window.fetch>(async (url) =>
    Response.json(url === "/api/project-intake/models" ? { models: [] } : draft),
  );
  vi.stubGlobal("fetch", fetch);
  setup();
  await expand();
  await screen.findByText(labels.noModels);
  expect(screen.queryByRole("button", { name: labels.run })).toBeNull();
  expect(screen.getByRole<HTMLButtonElement>("button", { name: en.intakeReview.submit }).disabled).toBe(false);
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    "/api/intake-review?intake=" + id,
    "/api/project-intake/models",
  ]);
});

it("discards a suggestion for a different checksum and reloads the detail", async () => {
  const fetch = vi.fn<typeof window.fetch>(async (url) => {
    if (url === "/api/project-intake/models") return Response.json({ models: [model] });
    if (url === "/api/intake-review/fidelity") return Response.json({ ...result, sha256: "b".repeat(64) });
    return Response.json(draft);
  });
  vi.stubGlobal("fetch", fetch);
  setup();
  await expand();
  fireEvent.click(await screen.findByRole("button", { name: labels.run }));
  await screen.findByText(labels.errors.stale);
  expect(screen.queryByText(result.read_back.conclusion)).toBeNull();
  expect(fetch.mock.calls.filter(([url]) => url === "/api/intake-review?intake=" + id)).toHaveLength(2);
});

it.each(["session", "checksum"])("aborts an old check when the %s changes", async (change) => {
  let currentDraft = draft;
  let signal: AbortSignal | null | undefined;
  let finish = () => {};
  const pending = new Promise<Response>((resolve) => {
    finish = () => resolve(Response.json(result));
  });
  const fetch = vi.fn<typeof window.fetch>(async (url, init) => {
    if (url === "/api/project-intake/models") return Response.json({ models: [model] });
    if (url === "/api/intake-review/fidelity") {
      signal = init?.signal;
      return pending;
    }
    return Response.json(currentDraft);
  });
  vi.stubGlobal("fetch", fetch);
  const { review, rerender, queries } = setup();
  await expand();
  fireEvent.click(await screen.findByRole("button", { name: labels.run }));
  await screen.findByText(labels.running);
  if (change === "session") {
    rerender(review("second"));
  } else {
    currentDraft = { ...draft, sha256: "b".repeat(64), title: "Updated scope" };
    await act(() => queries.invalidateQueries({ queryKey: ["intake-review", "first", id] }));
    await screen.findByRole("heading", { name: "Updated scope" });
  }
  expect(signal?.aborted).toBe(true);
  await act(async () => finish());
  expect(screen.queryByText(result.read_back.conclusion)).toBeNull();
  expect(screen.queryByText(labels.running)).toBeNull();
});

it("runs an authorized cloud fidelity check on a public draft without recording a decision", async () => {
  const connectionId = "9a33cb02-fa5c-40f4-bc2e-591c368e754e";
  const publicDraft = { ...draft, sensitivity: "public" };
  const calls: { url: string; body?: unknown }[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url === "/api/project-intake/models") return Response.json({ models: [] });
    if (url === "/api/project-intake/grants") {
      return Response.json({
        grants: [
          {
            connection_id: connectionId,
            provider: "openai",
            model: "gpt-5-mini",
            researcher_id: "r1",
            granted_at: "2026-12-13T00:00:00Z",
          },
        ],
      });
    }
    if (url === "/api/intake-review/fidelity") {
      return Response.json({
        ...result,
        model: "gpt-5-mini",
        connection_id: connectionId,
      });
    }
    return Response.json(publicDraft);
  });
  vi.stubGlobal("fetch", fetch);
  setup();
  await expand();
  fireEvent.click(await screen.findByRole("button", { name: labels.runCloud }));
  expect(await screen.findByText(result.comparison.reason)).toBeTruthy();
  const fidelityCall = calls.find((entry) => entry.url === "/api/intake-review/fidelity");
  expect(fidelityCall?.body).toEqual({
    id,
    sha256: draft.sha256,
    item_id: "i1",
    connection_id: connectionId,
    definition_ids: [],
  });
  expect(calls.some((entry) => entry.url.includes("confirm"))).toBe(false);
});
