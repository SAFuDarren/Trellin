import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { LEAN_TYPE, SEARCH_SCOPE, resultReviewMetadata } from "../../e2e/work-results-fixture";
import type { EvidenceDetail, EvidenceReceipt } from "../api/workResults";
import "../i18n";
import en from "../i18n/en.json";
import { WorkResultsPage } from "./WorkResultsPage";

const CLAIM = "20000000-0000-4000-8000-000000000001";
const EVIDENCE = "20000000-0000-4000-8000-000000000002";
const CHECK = "20000000-0000-4000-8000-000000000003";
const DATE = "2026-11-01T12:10:01Z";
const DIGEST = "a".repeat(64);
const labels = en.workResults;

const receipt: EvidenceReceipt = {
  evidence_id: EVIDENCE,
  claim_id: CLAIM,
  contract_sha256: DIGEST,
  issuance_sha256: DIGEST,
  issued_at: DATE,
  kind: "lean",
  verdict: "verified",
  diff_status: "exact",
  review_status: "approved",
  needs_recheck: true,
  artifact_sha256: DIGEST,
  attempt_id: null,
  audit_attempt_id: null,
  verification_attempt_id: null,
  verifier_name: "Fixture checker",
  verifier_version: "1",
  lean_check_id: CHECK,
  review_id: null,
  reviewed_by: null,
  reviewed_at: null,
  placement: { status: "historical", reason: "superseded", node_id: null },
};

const details: EvidenceDetail = {
  available: true,
  receipt,
  frozen_scope: {
    title: "Historical fixture",
    statement: "Every proposition implies itself.",
    effective_status: "superseded",
    hypotheses: [],
    conclusion: null,
  },
  check: {
    id: CHECK,
    sha256: DIGEST,
    statement_id: CLAIM,
    statement_sha256: DIGEST,
    statement_version: 1,
    target: "goal",
    recorded_at: DATE,
    actual_type: LEAN_TYPE,
    statement_type: LEAN_TYPE,
  },
  ...resultReviewMetadata(EVIDENCE, DATE),
};

async function openEvidence(detail: EvidenceDetail) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init: RequestInit) => {
      expect(init.method).toBe("GET");
      const url = new URL(path, "https://fixture.example");
      if (url.pathname.endsWith("/detail")) {
        expect(url.searchParams.get("evidence")).toBe(EVIDENCE);
        return Response.json(detail);
      }
      expect(url.pathname).toBe("/api/work-results/evidence");
      return Response.json({
        available: true,
        items: [receipt],
        counts: { historical: 1 },
        page: { limit: 25, has_more: false, next_cursor: null },
      });
    }),
  );
  const query = new QueryClient();
  render(
    <QueryClientProvider client={query}>
      <WorkResultsPage session="fixture" sub="results/evidence" />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: /Lean evidence.*Historical/ }));
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps a historical checked type, unrecorded fidelity, and scoped literature reviews distinct", async () => {
  await openEvidence(details);

  const machine = within(screen.getByRole("region", { name: labels.machineVerification }));
  expect(await machine.findByText(LEAN_TYPE)).toBeTruthy();
  expect(machine.getByText(en.status.verified)).toBeTruthy();
  expect(machine.getByText(labels.evidenceStatus.exact)).toBeTruthy();
  expect(machine.getByRole("status").textContent).toBe(labels.reasons.evidence_needs_recheck);

  const fidelity = within(screen.getByRole("region", { name: labels.sourceFidelity.title }));
  expect(fidelity.getByText(labels.sourceFidelity.notRecorded)).toBeTruthy();
  expect(fidelity.queryByText(en.status.approved)).toBeNull();

  const literature = within(screen.getByRole("region", { name: labels.literature.title }));
  expect(literature.getByText(labels.literature.scope.evidence)).toBeTruthy();
  expect(literature.getByText(labels.literature.scope.claim)).toBeTruthy();
  expect(literature.getByText(labels.literature.assessment.not_found)).toBeTruthy();
  expect(literature.getByText(labels.literature.status.needs_review)).toBeTruthy();
  expect(literature.getByText(labels.literature.status.superseded)).toBeTruthy();
  expect(literature.getAllByText(SEARCH_SCOPE)).toHaveLength(2);
  expect(literature.getByText("Compared fixture source")).toBeTruthy();
  expect(literature.getByText("Lemma 2")).toBeTruthy();
  expect(literature.getByText(labels.literature.source.withdrawn)).toBeTruthy();
  expect(literature.queryByText("Uncompared fixture source")).toBeNull();
});

it.each([
  [undefined, labels.literature.unavailable],
  [{ available: false, reviews: [], claim_sources: [] }, labels.literature.unavailable],
  [{ available: true, reviews: [], claim_sources: [] }, labels.literature.empty],
] as const)("reports absent or empty literature records without inferring fidelity", async (literature, message) => {
  await openEvidence({
    ...details,
    check: null,
    source_fidelity: undefined,
    literature: literature && { ...literature, reviews: [], claim_sources: [] },
  });
  expect(await screen.findByText(labels.sourceFidelity.unavailable)).toBeTruthy();
  expect(screen.getByText(message)).toBeTruthy();
  expect(screen.queryByText(LEAN_TYPE)).toBeNull();
});

const exactAddress = `results/evidence/${EVIDENCE}`;
const frozenStatement = details.frozen_scope!.statement!;

function openEvidenceAddress(sub: string, response: (session: string | null) => Response) {
  const fetch = vi.fn(async (path: string, init: RequestInit) => {
    expect(path).toBe(`/api/work-results/evidence/detail?evidence=${EVIDENCE}`);
    expect(init.method).toBe("GET");
    return response(new Headers(init.headers).get("X-RM-Session"));
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  const tree = (session: string, workspace: string) => (
    <QueryClientProvider client={client}>
      <WorkResultsPage sub={sub} session={session} workspace={workspace} />
    </QueryClientProvider>
  );
  const { rerender } = render(tree("fixture-a", "workspace-a"));
  return { fetch, switchProject: () => rerender(tree("fixture-b", "workspace-b")) };
}

it("opens one historical receipt by ID without reading the result inventory", async () => {
  const { fetch } = openEvidenceAddress(exactAddress, () => Response.json(details));
  expect(await screen.findByText(frozenStatement)).toBeTruthy();
  expect(screen.getByText(labels.placement.historical)).toBeTruthy();
  expect(screen.getByText(labels.reasons.evidence_needs_recheck)).toBeTruthy();
  expect(document.activeElement).toBe(screen.getByRole("region", { name: labels.recordDetail }));
  expect(fetch).toHaveBeenCalledTimes(1);
});

it("rejects a malformed evidence address without reading any record", async () => {
  const { fetch } = openEvidenceAddress(exactAddress + "/extra", () => Response.json(details));
  expect((await screen.findByRole("alert")).textContent).toBe(labels.invalidEvidenceLink);
  expect(fetch).not.toHaveBeenCalled();
});

it("rejects a detail response for any other evidence ID", async () => {
  const wrongId = "20000000-0000-4000-8000-000000000005";
  openEvidenceAddress(exactAddress, () => Response.json({ ...details, receipt: { ...receipt, evidence_id: wrongId } }));
  expect((await screen.findByRole("alert")).textContent).toBe(labels.errors["results.evidence_link_mismatch"]);
  expect(screen.queryByText(frozenStatement)).toBeNull();
});

it.each([
  [403, labels.errors.forbidden],
  [404, labels.errors.missing],
])("hides the old receipt when another project returns HTTP %s", async (status, message) => {
  const { fetch, switchProject } = openEvidenceAddress(exactAddress, (session) =>
    session === "fixture-a" ? Response.json(details) : Response.json({ error: "Fixture denial" }, { status }),
  );
  expect(await screen.findByText(frozenStatement)).toBeTruthy();
  switchProject();
  expect(screen.queryByText(frozenStatement)).toBeNull();
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(screen.queryByText(LEAN_TYPE)).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(2);
});
