import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import en from "../i18n/en.json";
import { GoalReview } from "./GoalReview";

const goalId = "11000000-0000-4000-8000-000000000001";
const recordId = "11000000-0000-4000-8000-000000000002";
const missingId = "11000000-0000-4000-8000-000000000003";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

async function renderReview() {
  const proposal = {
    goal_id: goalId,
    title: "Compare statements",
    objective: "Check the starting premise.",
    domain: "lean-core",
    sensitivity: "restricted",
    status: "ready",
    basis: [
      {
        id: recordId,
        wording: "Equality on naturals.",
        kind: "hypothesis",
        version: 1,
        formal: {
          lean: {
            proposition: "n = n",
            parameters: [
              { name: "n", type: "Nat" },
              { name: "h", type: "n > 0" },
            ],
          },
        },
        source: {
          kind: "human_entry",
          title: "Research notes",
          location: "Section 2",
          page: 4,
          note: "A first observation.",
          premise_request_id: recordId,
        },
        stale: false,
      },
    ],
    discussion: {
      state: "available",
      alternatives: [{ wording: "Another observation.", reason: "Different premise", basis_ids: [missingId] }],
    },
    candidates: [
      {
        id: "11000000-0000-4000-8000-000000000004",
        wording: "A legacy formula",
        formal: { formula: "x = x", extra: { original: "Metadata retained" } },
        provenance_kind: "human",
      },
    ],
  };
  const matches = [
    { kind: "source", title: null, id: recordId, exact_key: "source:internal-key", state: "unconfirmed" },
    { kind: "failure", title: missingId, id: missingId, exact_key: null, state: "no_result" },
  ];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string) => Response.json(path === "/api/goal-review/related" ? { matches } : proposal)),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <GoalReview session="fixture" goalId={goalId} onOpen={vi.fn()} />
    </QueryClientProvider>,
  );
  await screen.findByRole("heading", { name: proposal.title });
}

it("separates parameter declarations, source facts and legacy formulas from technical records", async () => {
  await renderReview();
  expect(screen.getByText("n = n")).toBeTruthy();
  expect(screen.getByText(/n : Nat/).textContent).toBe("n : Nat\nh : n > 0");
  for (const text of ["Research notes", "Section 2", "4", "A first observation.", "x = x"]) {
    expect(screen.getByText(text).closest("details")).toBeNull();
  }
  expect(screen.getByText(/premise_request_id/).closest("details")?.open).toBe(false);
  expect(screen.getByText(/Metadata retained/).closest("details")?.open).toBe(false);
  expect(screen.getByText(missingId).closest("details")?.open).toBe(false);
  expect(screen.queryByRole("radio")).toBeNull();
  fireEvent.click(screen.getByText(en.reviewContent.source));
  expect(screen.getByText(/premise_request_id/).closest("details")?.open).toBe(true);
});

it("gives untitled related records distinct labels and keeps their identifiers available on request", async () => {
  await renderReview();
  fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Equality" } });
  fireEvent.click(screen.getByRole("button", { name: en.goalReview.related.search }));
  const results = within(await screen.findByRole("list", { name: en.goalReview.related.results }));
  expect(results.getByText("Untitled record 1")).toBeTruthy();
  expect(results.getByText("Untitled record 2")).toBeTruthy();
  for (const identifier of ["source:internal-key", missingId]) {
    expect(results.getByText(identifier).closest("details")?.open).toBe(false);
  }
});
