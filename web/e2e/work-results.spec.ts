import { expect, test, type Page } from "@playwright/test";
import type { DeliveryResult, EvidenceReceipt, Page as ResultPage } from "../src/api/workResults";
import { openDestination } from "./navigation";
import { LEAN_TYPE, SEARCH_SCOPE, resultReviewMetadata } from "./work-results-fixture";

const WORKSPACE = "10000000-0000-4000-8000-000000000001";
const TASK = "20000000-0000-4000-8000-000000000001";
const RUN = "30000000-0000-4000-8000-000000000001";
const REVIEW = "40000000-0000-4000-8000-000000000001";
const CLAIM = "50000000-0000-4000-8000-000000000001";
const OFFER = "60000000-0000-4000-8000-000000000001";
const OTHER_OFFER = "60000000-0000-4000-8000-000000000002";
const EVIDENCE = "70000000-0000-4000-8000-000000000001";
const CHECK = "80000000-0000-4000-8000-000000000001";
const DIGEST = "a".repeat(64);
const DELIVERY_DIGEST = "b".repeat(64);
const EVIDENCE_DIGEST = "c".repeat(64);
const ISSUANCE_DIGEST = "d".repeat(64);
const DATE = "2026-11-01T12:10:01Z";
const NODE = `lean:${CHECK}`;
const TARGET = { claim_id: CLAIM, contract_sha256: DIGEST, node_id: NODE };

const accepted = { task_id: TASK, generation: 2, delivery_sha256: DELIVERY_DIGEST };
const review = { task_id: REVIEW, generation: 1, delivery_sha256: "e".repeat(64) };
const decision = { run_id: RUN, action_id: "e0000000-0000-4000-8000-000000000001", decision: "attach", target: TARGET };
const delivery: DeliveryResult = {
  ...accepted,
  title: "Reviewed draft",
  agent_name: "Fixture agent",
  mode: "draft",
  status: "accepted",
  delivered_at: DATE,
  placement: { status: "unplaced", reason: "claim_binding_unavailable" },
  review: null,
  predecessor: null,
  squad: { run_id: RUN, offer_id: OFFER, stage: "rework", verdict: null, outcome: "pass" },
};
const evidence: EvidenceReceipt = {
  evidence_id: EVIDENCE,
  claim_id: CLAIM,
  contract_sha256: DIGEST,
  issuance_sha256: ISSUANCE_DIGEST,
  issued_at: DATE,
  kind: "lean",
  verdict: "verified",
  diff_status: "exact",
  review_status: "approved",
  needs_recheck: false,
  artifact_sha256: EVIDENCE_DIGEST,
  attempt_id: null,
  audit_attempt_id: null,
  verification_attempt_id: null,
  verifier_name: "Fixture checker",
  verifier_version: "1",
  lean_check_id: CHECK,
  review_id: null,
  reviewed_by: null,
  reviewed_at: null,
  placement: { status: "attached", reason: "recorded_check", node_id: NODE },
};
const resultPage = <T>(
  items: T[],
  counts: Record<string, number> = {},
  cursor: string | null = null,
  available = true,
): ResultPage<T> => ({
  available,
  items,
  counts,
  page: { limit: 25, has_more: cursor !== null, next_cursor: cursor },
});

async function mockReads(page: Page, respond: (url: URL) => unknown) {
  const requests: { method: string; url: URL }[] = [];
  await page.route(/\/api\/(?:work-results(?:\/[^?]+)?|v1\/workspaces\/[^/]+\/research-issues)(?:\?.*)?$/, (route) => {
    const url = new URL(route.request().url());
    requests.push({ method: route.request().method(), url });
    return route.fulfill({ json: respond(url) });
  });
  await page.route("**/api/inbox", (route) =>
    route.fulfill({
      json: { items: [], review_identity: { workspace_id: WORKSPACE, display_name: "Fixture researcher" } },
    }),
  );
  return requests;
}

async function openResults(page: Page) {
  await page.goto("/#session=fixture");
  await openDestination(page, "Results");
}

test("Work Results distinguishes an empty inventory and an older unsupported project", async ({ page }) => {
  await mockReads(page, (url) => resultPage([], {}, null, !url.pathname.endsWith("/evidence")));
  await openResults(page);
  await expect(page.getByText("No Agent deliveries have been recorded in this project.")).toBeVisible();
  await page.getByRole("link", { name: "Recorded evidence" }).click();
  await expect(page.getByText("Results are unavailable for this project version.", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: "Load more" })).toHaveCount(0);
});

test("Work Results keeps recorded placements, unbound deliveries and historical versions in the cursor inventory", async ({
  page,
}) => {
  const next = "opaque:+/=";
  const attached = {
    ...delivery,
    placement: { status: "attached", reason: "recorded_claim" },
    placement_decision: decision,
  };
  const untargeted = { ...delivery, title: "Independent task", task_id: TASK.slice(0, -1) + "2", squad: undefined };
  const supporting = {
    ...delivery,
    title: "Review of prior version",
    task_id: TASK.slice(0, -1) + "3",
    placement: { status: "supporting", reason: "review_of_delivery" },
  };
  const historical = {
    ...delivery,
    title: "Prior version",
    task_id: TASK.slice(0, -1) + "4",
    placement: { status: "historical", reason: "superseded_by_rework" },
  };
  const requests = await mockReads(page, (url) => {
    if (url.pathname.endsWith("/detail")) return { available: true, item: { ...attached, squad: undefined } };
    const counts = { attached: 1, unplaced: 1, supporting: 1, historical: 1 };
    if (url.searchParams.has("cursor")) return resultPage([historical], counts);
    return resultPage([attached, untargeted, supporting], counts, next);
  });
  await openResults(page);
  await expect(page.getByRole("button", { name: /Reviewed draft.*Attached/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /Independent task.*Untargeted/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /Review of prior version.*Supporting artifact/ })).toBeVisible();
  await page.getByRole("button", { name: "Load more" }).click();
  await expect(page.getByRole("button", { name: /Prior version.*Historical/ })).toBeVisible();
  await expect(page.getByText("4 of 4 records loaded")).toBeVisible();
  await page.getByRole("button", { name: /Reviewed draft/ }).click();
  const detail = page.getByRole("region", { name: "Recorded version" });
  await expect(detail.getByText(DELIVERY_DIGEST, { exact: true })).toBeVisible();
  await expect(detail.getByRole("link", { name: "Open Agent task" })).toHaveAttribute("href", `#agent-work/${TASK}`);
  await expect(detail.getByRole("link", { name: "Open map node" })).toHaveAttribute(
    "href",
    `#workbench/claim/${CLAIM}/node/${encodeURIComponent(NODE)}`,
  );
  expect(requests.every(({ method }) => method === "GET")).toBe(true);
  expect(requests.some(({ url }) => url.searchParams.get("cursor") === next)).toBe(true);
  expect(requests.some(({ url }) => url.searchParams.get("task") === TASK)).toBe(true);
});

test("Work Results previews an exact recorded run and requires deliberate evidence offer selection", async ({
  page,
}) => {
  const missing = {
    ...evidence,
    evidence_id: EVIDENCE.slice(0, -1) + "2",
    kind: "numeric",
    placement: { status: "unplaced", reason: "frozen_claim_unavailable", node_id: null },
  };
  const requests = await mockReads(page, (url) => {
    switch (url.pathname) {
      case "/api/work-results":
        return resultPage([delivery], { unplaced: 1 });
      case "/api/work-results/detail":
        return { available: true, item: { ...delivery, squad: undefined } };
      case "/api/work-results/delivery-placement-preview":
        return {
          available: true,
          run: { id: RUN, offer_id: OFFER },
          delivery: accepted,
          accepting_review: review,
          placement: { status: "candidate", reason: "recorded_proof_note" },
          proposal: {
            target: TARGET,
            delivery: accepted,
            basis: {
              run_id: RUN,
              offer_id: OFFER,
              proof_note: { claim_id: CLAIM, node_id: NODE, draft_revision: REVIEW },
            },
          },
          formal_verification: "not_recorded",
          adoption: "not_recorded",
        };
      case "/api/work-results/evidence":
        return resultPage([evidence, missing], { attached: 1, unplaced: 1 });
      case "/api/work-results/evidence/detail":
        return url.searchParams.get("evidence") === EVIDENCE
          ? {
              available: true,
              receipt: evidence,
              frozen_scope: {
                title: "Frozen review fixture",
                statement: "A fixed statement.",
                hypotheses: [],
                conclusion: null,
                effective_status: "proved",
              },
              ...resultReviewMetadata(EVIDENCE, DATE),
              check: {
                id: CHECK,
                sha256: review.delivery_sha256,
                statement_id: CLAIM,
                statement_sha256: DIGEST,
                statement_version: 4,
                target: "goal",
                recorded_at: DATE,
                actual_type: LEAN_TYPE,
                statement_type: LEAN_TYPE,
              },
            }
          : { available: true, receipt: missing, frozen_scope: null };
      case "/api/work-results/placement-preview": {
        const selected = url.searchParams.get("offer");
        const stale = selected === OTHER_OFFER;
        return {
          offer: { id: selected, claim_id: CLAIM, inputs: [], proof_note: null },
          evidence_id: EVIDENCE,
          receipt: evidence,
          placement: stale
            ? { status: "needs_recheck", reason: "input_changed" }
            : { status: "candidate", reason: "shared_frozen_claim" },
          proposal: stale ? null : { ...TARGET, offer_id: OFFER, evidence_id: EVIDENCE },
        };
      }
      default:
        return {
          items: [OFFER, OTHER_OFFER].map((id) => ({ id, direction: { title: "Matching offer", claim_id: CLAIM } })),
        };
    }
  });
  await openResults(page);
  await page.getByRole("button", { name: /Reviewed draft.*Unplaced/ }).click();
  const detail = page.getByRole("region", { name: "Recorded version" });
  const preview = detail.getByRole("button", { name: "Preview placement" });
  await expect(preview).toBeVisible();
  expect(requests.filter(({ url }) => url.pathname.endsWith("placement-preview"))).toHaveLength(0);
  await preview.click();
  await expect(detail.getByText("Placement candidate", { exact: true })).toBeVisible();
  await expect(detail.getByText("No formal verification recorded for this preview")).toBeVisible();
  await expect(detail.getByText(review.delivery_sha256, { exact: true })).toBeVisible();
  await expect(detail.getByText(NODE, { exact: true })).toHaveCount(2);
  expect(
    requests.some(
      ({ url }) => url.pathname.endsWith("/delivery-placement-preview") && url.searchParams.get("run") === RUN,
    ),
  ).toBe(true);
  await expect(page.getByRole("button", { name: /Reviewed draft.*Unplaced/ })).toBeVisible();

  await page.getByRole("link", { name: "Recorded evidence" }).click();
  await page.getByRole("button", { name: /Numerical evidence.*Unresolved/ }).click();
  await expect(detail.getByText("This version has no current frozen claim to preview against.")).toBeVisible();
  await expect(preview).toHaveCount(0);
  await page.getByRole("button", { name: /Lean evidence.*Attached/ }).click();
  await expect(detail.getByText("A fixed statement.")).toBeVisible();
  const machine = detail.getByRole("region", { name: "Machine verification" });
  await expect(machine.getByText(LEAN_TYPE)).toBeVisible();
  await expect(machine.getByText("Verified", { exact: true })).toBeVisible();
  await expect(machine.getByText(ISSUANCE_DIGEST, { exact: true })).toBeVisible();
  const fidelity = detail.getByRole("region", { name: "Source fidelity" });
  await expect(fidelity.getByText("No source-fidelity review is recorded.")).toBeVisible();
  const literature = detail.getByRole("region", { name: "Literature comparison" });
  await expect(literature.getByText("No match found in the recorded search")).toBeVisible();
  await expect(literature.getByText(SEARCH_SCOPE).first()).toBeVisible();
  await expect(literature.getByText("Withdrawn", { exact: true })).toBeVisible();
  await expect(literature.getByText("Uncompared fixture source")).toHaveCount(0);
  await expect(detail.getByRole("link", { name: "Open recorded claim" })).toHaveAttribute(
    "href",
    `#workbench/claim/${CLAIM}`,
  );
  const offer = detail.getByRole("combobox", { name: "Work offer to compare" });
  await expect(detail.getByText(/Several offers refer to this claim/)).toBeVisible();
  await expect(preview).toBeDisabled();
  await offer.selectOption(OFFER);
  await expect(preview).toBeEnabled();
  expect(requests.filter(({ url }) => url.pathname === "/api/work-results/placement-preview")).toHaveLength(0);
  await preview.click();
  await expect(detail.getByText("The chosen offer and evidence share the same frozen claim.")).toBeVisible();
  expect(
    requests.some(
      ({ url }) => url.searchParams.get("offer") === OFFER && url.searchParams.get("evidence") === EVIDENCE,
    ),
  ).toBe(true);
  await offer.selectOption(OTHER_OFFER);
  await expect(detail.getByText("Placement candidate", { exact: true })).toHaveCount(0);
  await preview.click();
  await expect(detail.getByText("A pinned input has changed.")).toBeVisible();
  await expect(detail.getByText("Placement candidate", { exact: true })).toHaveCount(0);
  expect(requests.every(({ method }) => method === "GET")).toBe(true);
});
