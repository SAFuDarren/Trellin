import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import "../i18n";
import en from "../i18n/en.json";
import type { DeliveryResult, EvidenceReceipt, Page } from "../api/workResults";
import { WorkResultsPage } from "../pages/WorkResultsPage";

const TASK = "10000000-0000-4000-8000-000000000001";
const RUN = "20000000-0000-4000-8000-000000000001";
const CLAIM = "30000000-0000-4000-8000-000000000001";
const OFFER = "40000000-0000-4000-8000-000000000001";
const EVIDENCE = "50000000-0000-4000-8000-000000000001";
const WORKSPACE = "60000000-0000-4000-8000-000000000001";
const DIGEST = "a".repeat(64);
const OTHER = "b".repeat(64);
const DATE = "2026-11-01T12:10:01Z";
const labels = en.workResults;

const delivery: DeliveryResult = {
  task_id: TASK,
  generation: 1,
  title: "Fixture delivery",
  agent_name: "Fixture agent",
  mode: "draft",
  status: "accepted",
  delivered_at: DATE,
  delivery_sha256: DIGEST,
  review: null,
  predecessor: null,
  placement: { status: "unplaced", reason: "claim_binding_unavailable" },
  squad: { run_id: RUN, offer_id: OFFER, stage: "rework", verdict: null, outcome: "pass" },
};
const evidence: EvidenceReceipt = {
  evidence_id: EVIDENCE,
  claim_id: CLAIM,
  contract_sha256: DIGEST,
  issuance_sha256: OTHER,
  issued_at: DATE,
  kind: "numeric",
  verdict: "inconclusive",
  diff_status: "undetermined",
  review_status: "pending",
  needs_recheck: false,
  artifact_sha256: "c".repeat(64),
  attempt_id: null,
  audit_attempt_id: null,
  verification_attempt_id: null,
  verifier_name: "fixture",
  verifier_version: "1",
  lean_check_id: null,
  review_id: null,
  reviewed_by: null,
  reviewed_at: null,
  placement: { status: "attached", reason: "frozen_claim", node_id: `goal:${CLAIM}` },
};
const resultPage = <T,>(items: T[], available = true, cursor: string | null = null): Page<T> => ({
  available,
  items,
  counts: { unplaced: items.length },
  page: { limit: 25, has_more: cursor !== null, next_cursor: cursor },
});
const details = {
  available: true,
  receipt: evidence,
  frozen_scope: { title: "Fixture frozen scope", statement: "A recorded statement", hypotheses: [], conclusion: null },
  check: null,
};

function launch(view: "results" | "results/evidence" = "results") {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const tree = (workspace: string) => (
    <QueryClientProvider client={client}>
      <WorkResultsPage session="fixture" workspace={workspace} sub={view} />
    </QueryClientProvider>
  );
  const rendered = render(tree(WORKSPACE));
  return (workspace: string) => rendered.rerender(tree(workspace));
}

function mock(document: (url: URL) => unknown) {
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    const url = new URL(path, "https://fixture.example");
    expect(init.method).toBe("GET");
    expect(init.body).toBeUndefined();
    return Response.json(document(url));
  });
  vi.stubGlobal("fetch", fetch);
  return fetch;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([true, false])(
  "distinguishes an empty inventory from unavailable storage (available=%s)",
  async (available) => {
    mock(() => resultPage([], available));
    launch();
    expect(await screen.findByText(available ? labels.deliveriesEmpty : labels.unavailable)).toBeTruthy();
    expect(screen.queryByRole("button", { name: labels.more })).toBeNull();
  },
);

it("loads opaque cursors and retains untargeted, supporting, and historical receipts", async () => {
  const supporting = {
    ...delivery,
    title: "Supporting review",
    task_id: TASK.slice(0, -1) + "2",
    placement: { status: "supporting", reason: "review_of_delivery" },
  };
  const archived = {
    ...delivery,
    title: "Historical draft",
    task_id: TASK.slice(0, -1) + "3",
    placement: { status: "historical", reason: "archived_run" },
  };
  const cursor = "opaque/:+ =";
  const fetch = mock((url) => {
    expect(url.pathname).toBe("/api/work-results");
    expect(url.searchParams.get("limit")).toBe("25");
    if (url.searchParams.has("cursor")) {
      expect(url.searchParams.get("cursor")).toBe(cursor);
      return resultPage([archived]);
    }
    return {
      ...resultPage([{ ...delivery, squad: undefined }, supporting], true, cursor),
      counts: { unplaced: 1, historical: 1, supporting: 1 },
    };
  });
  launch();
  expect(await screen.findByText(labels.placement.untargeted)).toBeTruthy();
  expect(screen.getByText(labels.placement.supporting)).toBeTruthy();
  expect(screen.getByText("2 of 3 records loaded")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: labels.more }));
  expect(await screen.findByText(labels.placement.historical)).toBeTruthy();
  expect(screen.getByText("3 of 3 records loaded")).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("checks task generation and digest against its recorded run and rejects an unrelated newer version", async () => {
  const newest = { ...delivery, generation: 2, delivery_sha256: OTHER };
  const fetch = mock((url) => {
    if (url.pathname.endsWith("/detail")) {
      expect(url.searchParams.get("task")).toBe(TASK);
      return { available: true, item: newest };
    }
    if (url.pathname.endsWith("/squad-run")) {
      expect(url.searchParams.get("run")).toBe(RUN);
      return { available: true, run: { id: RUN }, items: [newest] };
    }
    return resultPage([delivery]);
  });
  launch();
  fireEvent.click(await screen.findByRole("button", { name: /Fixture delivery/ }));
  const pane = screen.getByRole("region", { name: labels.recordDetail });
  expect(await within(pane).findByRole("alert")).toHaveProperty("textContent", labels.errors["results.record_changed"]);
  expect(within(pane).getByText(DIGEST)).toBeTruthy();
  expect(within(pane).queryByText(OTHER)).toBeNull();
  expect(within(pane).queryByRole("link", { name: labels.openTask })).toBeNull();
  expect(within(pane).queryByRole("button", { name: labels.previewAction })).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(3);
});

it("opens the exact frozen evidence and rejects a changed issuance digest", async () => {
  let altered = false;
  const fetch = mock((url) => {
    if (url.pathname.endsWith("/research-issues")) return { items: [] };
    if (url.pathname.endsWith("/detail")) {
      expect(url.searchParams.get("evidence")).toBe(EVIDENCE);
      return altered ? { ...details, receipt: { ...evidence, issuance_sha256: DIGEST } } : details;
    }
    return resultPage([evidence]);
  });
  const switchWorkspace = launch("results/evidence");
  fireEvent.click(await screen.findByRole("button", { name: /Numerical evidence/ }));
  expect(await screen.findByText("A recorded statement")).toBeTruthy();
  expect(screen.getByRole("link", { name: labels.openClaim }).getAttribute("href")).toBe(`#workbench/claim/${CLAIM}`);
  altered = true;
  switchWorkspace("60000000-0000-4000-8000-000000000002");
  expect(screen.queryByRole("region", { name: labels.recordDetail })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: /Numerical evidence/ }));
  expect(await screen.findByRole("alert")).toHaveProperty("textContent", labels.errors["results.record_changed"]);
  expect(screen.queryByText("A recorded statement")).toBeNull();
  expect(fetch.mock.calls.filter(([path]) => path.includes("/detail"))).toHaveLength(2);
});

it("shows an unresolved receipt and blocks preview when its frozen claim is missing", async () => {
  const unresolved = {
    ...evidence,
    placement: { status: "unplaced", reason: "frozen_claim_unavailable", node_id: null },
  };
  const fetch = mock((url) =>
    url.pathname.endsWith("/detail")
      ? { available: true, receipt: unresolved, frozen_scope: null }
      : resultPage([unresolved]),
  );
  launch("results/evidence");
  fireEvent.click(await screen.findByRole("button", { name: /Numerical evidence.*Unresolved/ }));
  expect(await screen.findByText(labels.noEvidenceContext)).toBeTruthy();
  expect(screen.queryByRole("button", { name: labels.previewAction })).toBeNull();
  expect(screen.queryByRole("link", { name: labels.openClaim })).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(2);
});
