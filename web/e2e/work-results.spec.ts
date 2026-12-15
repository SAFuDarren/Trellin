import { expect, test, type Page } from "@playwright/test";
import type { DeliveryPlacementReceipt, EvidenceReceipt, Page as ResultPage } from "../src/api/workResults";
import { openDestination } from "./navigation";
import { FIXTURE_CLAIM_TITLE, mapClaim, openProof } from "./project-map";
import {
  CHECK,
  CLAIM,
  DATE,
  DELIVERY_PREVIEW,
  DIGEST,
  LEAN_TYPE,
  NODE,
  OFFER,
  PIN,
  PROPOSAL_DIGEST,
  REVIEWED_DELIVERY as delivery,
  REVIEW_DELIVERY as review,
  RUN,
  SEARCH_SCOPE,
  SCOPE_PREMISE,
  SCOPE_PREVIEW,
  TARGET,
  TARGET_LINK,
  TASK,
  WORKSPACE,
  decidedPreview,
  placedDelivery,
  recordedPlacement,
  resultReviewMetadata,
} from "./work-results-fixture";

const OTHER_OFFER = "60000000-0000-4000-8000-000000000002";
const EVIDENCE = "70000000-0000-4000-8000-000000000001";
const EVIDENCE_DIGEST = "c".repeat(64);
const ISSUANCE_DIGEST = "d".repeat(64);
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
    return route.fulfill({
      json: url.pathname.endsWith("/scope-premise-preview") ? { available: false } : respond(url),
    });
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
  const recorded = recordedPlacement({
    run_id: RUN,
    action_id: "e0000000-0000-4000-8000-000000000001",
    decision: "attach",
    proposal_sha256: PROPOSAL_DIGEST,
  });
  const attached = placedDelivery(recorded);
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
    if (url.pathname.endsWith("/detail"))
      return { available: true, original_available: true, item: { ...attached, squad: undefined } };
    if (url.pathname.endsWith("/delivery-placement-preview")) return decidedPreview(recorded);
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
  const digest = detail.getByText(delivery.delivery_sha256, { exact: true });
  await expect(digest).toBeHidden();
  await detail.locator("details").filter({ hasText: delivery.delivery_sha256 }).locator("summary").click();
  await expect(digest).toBeVisible();
  await expect(detail.getByRole("link", { name: "Open Agent task" })).toHaveAttribute("href", `#agent-work/${TASK}`);
  await expect(detail.getByRole("link", { name: "Open map node" })).toHaveAttribute("href", TARGET_LINK);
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
        return { available: true, original_available: true, item: { ...delivery, squad: undefined } };
      case "/api/work-results/delivery-placement-preview":
        return DELIVERY_PREVIEW;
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
  await expect(detail.getByText("No formal verification recorded for this delivery")).toBeVisible();
  await expect(detail.getByText(review.delivery_sha256, { exact: true })).toBeHidden();
  await expect(detail.getByText(NODE, { exact: true }).first()).toBeHidden();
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
  const issuance = detail.getByText(ISSUANCE_DIGEST, { exact: true });
  await expect(issuance).toBeHidden();
  await detail.locator("details").filter({ hasText: ISSUANCE_DIGEST }).locator("summary").click();
  await expect(issuance).toBeVisible();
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
  const offer = detail.getByRole("combobox", { name: "Research issue to compare" });
  await expect(detail.getByText(/Several issues refer to this claim/)).toBeVisible();
  await expect(preview).toBeDisabled();
  await offer.selectOption({ label: "Matching offer (1)" });
  await expect(offer).toHaveValue(OFFER);
  await expect(preview).toBeEnabled();
  expect(requests.filter(({ url }) => url.pathname === "/api/work-results/placement-preview")).toHaveLength(0);
  await preview.click();
  await expect(detail.getByText("The chosen issue and evidence share the same frozen claim.")).toBeVisible();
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

async function mockPlacement(page: Page) {
  let saved: DeliveryPlacementReceipt | undefined;
  const writes: Parameters<typeof recordedPlacement>[0][] = [];
  const current = () => (saved ? placedDelivery(saved) : delivery);
  await mockReads(page, (url) => {
    if (url.pathname.endsWith("/delivery-placement-preview")) return saved ? decidedPreview(saved) : DELIVERY_PREVIEW;
    const item = current();
    if (url.pathname.endsWith("/detail")) return { available: true, item };
    return resultPage([item], { [item.placement.status]: 1 });
  });
  await page.route("**/api/work-results/delivery-placement-decision", async (route) => {
    expect(route.request().method()).toBe("POST");
    const action = route.request().postDataJSON() as Parameters<typeof recordedPlacement>[0];
    writes.push(action);
    saved = recordedPlacement(action);
    await route.fulfill({ json: { decision: saved } });
  });

  return { current, writes };
}

test("Work Results dismisses an exact preview and reopens the immutable decision", async ({ page }) => {
  const { writes } = await mockPlacement(page);
  await openResults(page);
  await page.getByRole("button", { name: /Reviewed draft.*Unplaced/ }).click();
  const detail = page.getByRole("region", { name: "Recorded version" });
  await expect(detail.getByRole("button", { name: "Dismiss placement" })).toHaveCount(0);
  await detail.getByRole("button", { name: "Preview placement" }).click();
  await expect(detail.getByText("1 input version recorded")).toBeVisible();
  const pinDigest = detail.getByText(PIN.sha256);
  await expect(pinDigest).toBeHidden();
  await detail.locator("details").filter({ hasText: PIN.sha256 }).locator("summary").click();
  await expect(pinDigest).toBeVisible();
  await expect(detail.getByRole("link", { name: "Open map node" })).toHaveAttribute("href", TARGET_LINK);
  expect(writes).toHaveLength(0);
  await detail.getByRole("button", { name: "Dismiss placement" }).click();
  const receipt = detail.getByRole("region", { name: "Recorded placement decision" });
  await expect(receipt.getByText("Placement dismissed", { exact: true })).toBeVisible();
  const proposalDigest = receipt.getByText(PROPOSAL_DIGEST);
  await expect(proposalDigest).toBeHidden();
  await receipt.getByText("Technical details", { exact: true }).click();
  await expect(proposalDigest).toBeVisible();
  expect(writes).toEqual([
    {
      run_id: RUN,
      action_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
      decision: "dismiss",
      proposal_sha256: PROPOSAL_DIGEST,
    },
  ]);
  await detail.getByRole("button", { name: "Close detail" }).click();
  await page.getByRole("button", { name: /Reviewed draft.*Placement dismissed/ }).click();
  await expect(receipt.getByText("Placement dismissed", { exact: true })).toBeVisible();
  const actionId = receipt.getByText(writes[0]!.action_id);
  await expect(actionId).toBeHidden();
  await receipt.getByText("Technical details", { exact: true }).click();
  await expect(actionId).toBeVisible();
  await expect(receipt.getByRole("link", { name: "Open map node" })).toHaveAttribute("href", TARGET_LINK);
  expect(writes).toHaveLength(1);
});

for (const [decision, button, label, viewport] of [
  ["attach", "Attach delivery", "Attached", { width: 1440, height: 900 }],
  ["dismiss", "Dismiss placement", "Placement dismissed", { width: 640, height: 460 }],
] as const) {
  test(`map Results keeps the exact receipt after ${decision} removes the last Unplaced row`, async ({ page }) => {
    await page.setViewportSize(viewport);
    const { current, writes } = await mockPlacement(page);
    // The first row has the same task ID and title but a different generation and digest.
    const canvasFields = { formal_verification: "not_recorded", adoption: "not_recorded", source_fidelity: "ready" };
    const historical = {
      ...delivery,
      ...canvasFields,
      generation: delivery.generation - 1,
      delivery_sha256: "9".repeat(64),
      placement: { status: "historical", reason: "superseded_by_rework" },
    };
    await page.route("**/api/project-canvas/work-results?*", (route) => {
      const item = current();
      const row = {
        ...item,
        ...canvasFields,
        placement_decision: item.placement_decision && { ...item.placement_decision, target_claim_status: "open" },
      };
      return route.fulfill({ json: resultPage([historical, row], { historical: 1, [row.placement.status]: 1 }) });
    });

    await page.goto("/#session=fixture");
    const canvas = page.locator(".project-canvas");
    await canvas.getByRole("button", { name: "Results", exact: true }).press("Enter");
    const results = canvas.getByRole("region", { name: "Results", exact: true });
    const filter = results.getByRole("combobox", { name: "Placement", exact: true });
    const earlier = results.getByRole("button", { name: /Reviewed draft.*Historical/ });
    await expect(earlier).toBeVisible();
    await filter.selectOption({ label: "Unplaced (1)" });
    await expect(earlier).toHaveCount(0);
    await results.getByRole("button", { name: /Reviewed draft.*Unplaced/ }).press("Enter");
    const detail = results.getByRole("region", { name: "Recorded version" });
    await expect(detail).toBeFocused();
    await detail.getByRole("button", { name: "Preview placement" }).press("Enter");
    const reads: string[] = [];
    page.on("request", (request) => {
      const path = new URL(request.url()).pathname;
      if (request.method() === "GET" && path.includes("/work-results")) reads.push(path);
    });
    await detail.getByRole("button", { name: button, exact: true }).press("Enter");

    // Only the refreshed inventory supplies this option. A transient receipt before refetch is insufficient.
    await expect(filter.getByRole("option", { name: `${label} (1)`, exact: true })).toHaveCount(1);
    await expect(filter.getByRole("option", { name: /Unplaced/ })).toHaveCount(0);
    await expect(filter.getByRole("option", { selected: true })).toHaveText("All placements");
    await expect(earlier).toHaveAttribute("aria-pressed", "false");
    const selected = results.getByRole("button", { name: new RegExp(`Reviewed draft.*${label}`) });
    await expect(selected).toHaveAttribute("aria-pressed", "true");
    await expect(detail.getByRole("heading", { name: delivery.title })).toBeVisible();
    const receipt = detail.getByRole("region", { name: "Recorded placement decision" });
    await expect(receipt.getByText(label, { exact: true })).toBeVisible();
    await expect(receipt).toBeFocused();
    await expect(detail.getByRole("button", { name: /Attach delivery|Dismiss placement/ })).toHaveCount(0);
    await receipt.getByText("Technical details", { exact: true }).press("Enter");
    await expect(receipt.getByText(writes[0]!.action_id, { exact: true })).toBeVisible();
    const version = detail.locator("details").filter({ hasText: delivery.delivery_sha256 });
    await version.locator("summary").press("Enter");
    await expect(version.getByText(delivery.delivery_sha256, { exact: true })).toBeVisible();
    await expect(version.getByText(String(delivery.generation), { exact: true })).toBeVisible();
    await detail.getByRole("button", { name: "Close detail" }).press("Enter");
    await expect(selected).toBeFocused();
    // One inventory refresh, one version read and one check of the recorded decision.
    expect(reads.sort()).toEqual([
      "/api/project-canvas/work-results",
      "/api/work-results/delivery-placement-preview",
      "/api/work-results/detail",
    ]);
    expect(writes).toEqual([
      {
        run_id: RUN,
        action_id: expect.stringMatching(/^[0-9a-f-]{36}$/),
        decision,
        proposal_sha256: PROPOSAL_DIGEST,
      },
    ]);
  });
}

test("a checked canvas node opens a historical receipt directly in a compact window", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  const graphClaim = "11111111-1111-4111-8111-111111111111";
  const graphEvidence = "77777777-7777-4777-8777-777777777777";
  const graphCheck = "66666666-6666-4666-8666-666666666666";
  const checkedType = "(∀ n : Nat, 0 + n = n) → ∀ n : Nat, n = 0 + n";
  const frozen = "Exact historical proposition for the selected check.";
  const historical = {
    ...evidence,
    claim_id: graphClaim,
    evidence_id: graphEvidence,
    lean_check_id: graphCheck,
    needs_recheck: true,
    placement: { status: "historical", reason: "superseded", node_id: null },
  };
  let denied = false;
  const requests = await mockReads(page, (url) => {
    if (url.pathname === "/api/work-results/evidence/detail" && url.searchParams.get("evidence") === graphEvidence) {
      return {
        available: true,
        receipt: historical,
        frozen_scope: {
          title: "Historical fixture",
          statement: frozen,
          effective_status: "superseded",
          hypotheses: [],
          conclusion: null,
        },
        check: {
          id: graphCheck,
          sha256: "9c41e0aa".repeat(8),
          statement_id: graphClaim,
          statement_sha256: DIGEST,
          statement_version: 2,
          target: "goal",
          recorded_at: DATE,
          actual_type: checkedType,
          statement_type: checkedType,
        },
        ...resultReviewMetadata(graphEvidence, DATE),
      };
    }
    return resultPage([evidence], { attached: 1, historical: 1 }, "later-page");
  });
  await page.route("**/api/work-results/evidence/detail?*", (route) =>
    denied ? route.fulfill({ status: 404, json: { error: "Research record unavailable." } }) : route.fallback(),
  );

  await page.goto("/#session=fixture");
  await openProof(page);
  const node = page.locator(".main-proof-graph").getByRole("button", { name: /^reverseZeroAdd,/ });
  await node.focus();
  await node.press("Enter");
  await expect(node).toHaveAttribute("aria-pressed", "true");
  await expect(page).toHaveURL(new RegExp(`/node/lean%3A${graphCheck}$`));
  const nodeAddress = page.url();
  const link = page.locator("#node-detail").getByRole("link", { name: "Open verification evidence" });
  await expect(link).toBeVisible();
  await link.focus();
  await link.press("Enter");

  const pane = page.getByRole("region", { name: "Recorded version" });
  await expect(pane.getByText(frozen)).toBeVisible();
  await expect(pane.getByText(checkedType)).toBeVisible();
  await expect(pane.getByText("Historical", { exact: true })).toBeVisible();
  await expect(pane.getByText("This evidence needs recheck.")).toBeVisible();
  await expect(pane).toBeFocused();
  expect(requests.length).toBeGreaterThan(0);
  expect(
    requests.every(
      ({ method, url }) =>
        method === "GET" &&
        url.pathname === "/api/work-results/evidence/detail" &&
        url.searchParams.get("evidence") === graphEvidence,
    ),
  ).toBe(true);

  await page.goBack();
  await expect(page).toHaveURL(nodeAddress);
  await expect(node).toHaveAttribute("aria-pressed", "true");
  denied = true;
  await link.press("Enter");
  await expect(pane.getByRole("alert")).toHaveText("This record is no longer available in the project.");
  await expect(pane.getByText(frozen)).toHaveCount(0);
});

test("locates an attached delivery on its existing map card in a compact window", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  const claim = "11111111-1111-4111-8111-111111111111";
  const receipt = recordedPlacement({
    run_id: RUN,
    action_id: OFFER,
    decision: "attach",
    proposal_sha256: PROPOSAL_DIGEST,
  });
  receipt.claim_id = claim;
  receipt.basis = {
    ...receipt.basis,
    proposal: {
      ...receipt.basis.proposal,
      target: { ...TARGET, claim_id: claim, node_id: "goal:" + claim },
      basis: { ...receipt.basis.proposal.basis, proof_note: null },
    },
  };
  const placed = placedDelivery(receipt);
  const row = {
    ...placed,
    formal_verification: "not_recorded",
    adoption: "not_recorded",
    source_fidelity: "ready",
    placement_decision: {
      ...placed.placement_decision!,
      target: receipt.basis.proposal.target,
      target_claim_status: "open",
    },
  };
  let changed = false;
  await mockReads(page, (url) => {
    if (url.pathname.endsWith("/delivery-placement-preview")) {
      const preview = decidedPreview(receipt);
      return changed ? { ...preview, placement: { status: "needs_recheck", reason: "proof_note_changed" } } : preview;
    }
    expect(url.pathname).toBe("/api/work-results/detail");
    expect(url.searchParams.get("task")).toBe(row.task_id);
    return { available: true, original_available: true, item: row };
  });
  const reads: string[] = [];
  await page.route("**/api/project-canvas/work-results?*", (route) => {
    expect(route.request().method()).toBe("GET");
    reads.push(route.request().url());
    return route.fulfill({ json: resultPage([row], { attached: 1 }) });
  });
  await page.goto("/#session=fixture");
  const canvas = page.locator(".project-canvas");
  const toggle = canvas.getByRole("button", { name: "Results", exact: true });
  await expect(toggle).toBeVisible();
  expect(reads).toHaveLength(0);
  await toggle.press("Enter");
  await canvas.getByRole("button", { name: /Reviewed draft.*Attached/ }).press("Enter");
  const locate = canvas.getByRole("button", { name: `Locate ${FIXTURE_CLAIM_TITLE} on the map` });
  await expect(locate).toBeVisible();
  await locate.press("Enter");
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeFocused();
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toHaveAttribute("aria-pressed", "true");
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  expect(reads).toHaveLength(1);

  await toggle.press("Enter");
  await canvas.getByRole("button", { name: /Reviewed draft.*Attached/ }).press("Enter");
  await expect(locate).toBeVisible();
  changed = true;
  await locate.press("Enter");
  const recorded = canvas.getByRole("region", { name: "Recorded placement decision" });
  await expect(recorded.getByRole("status")).toContainText("Needs recheck");
  await expect(locate).toHaveCount(0);
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
});

test("locates a reviewed revised goal from its original delivery", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  const revised = "11111111-1111-4111-8111-111111111111";
  await mockReads(page, (url) => {
    expect(url.pathname).toBe("/api/work-results/detail");
    return { available: true, original_available: true, item: delivery };
  });
  await page.route("**/api/project-canvas/work-results?*", (route) =>
    route.fulfill({ json: resultPage([delivery], { unplaced: 1 }) }),
  );
  await page.route("**/api/v1/workspaces/*/claims/*/graph", (route) =>
    route.fulfill({ json: { claim: { id: CLAIM, title: "Original synthetic goal" } } }),
  );
  await page.route("**/api/work-results/scope-premise-preview?*", (route) =>
    route.fulfill({
      json: {
        ...SCOPE_PREVIEW,
        placement: { status: "revised", reason: "recorded_scope_premise_decision" },
        proposal: null,
        proposal_sha256: null,
        decision: {
          condition_id: CHECK,
          condition_sha256: DIGEST,
          proposal_sha256: PROPOSAL_DIGEST,
          decision: "revise",
          reason: "Confirmed the revised scope.",
          basis: SCOPE_PREMISE,
          revised_claim_id: revised,
          version_id: CHECK,
          relation: { kind: "scope", source: "item:" + CHECK, target: "goal:" + revised },
        },
      },
    }),
  );
  await page.goto("/#session=fixture");
  const canvas = page.locator(".project-canvas");
  await canvas.getByRole("button", { name: "Results", exact: true }).press("Enter");
  await canvas.getByRole("button", { name: /Reviewed draft/ }).press("Enter");
  await canvas.getByRole("button", { name: `Locate ${FIXTURE_CLAIM_TITLE} on the map` }).press("Enter");
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeFocused();
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toHaveAttribute("aria-pressed", "true");
});

test("a researcher can review and dismiss a scope premise with the keyboard", async ({ page }) => {
  const writes: unknown[] = [];
  await mockReads(page, (url) =>
    url.pathname.endsWith("/detail")
      ? { available: true, original_available: true, item: delivery }
      : resultPage([delivery], { unplaced: 1 }),
  );
  await page.route("**/api/work-results/scope-premise-preview?*", (route) => route.fulfill({ json: SCOPE_PREVIEW }));
  await page.route("**/api/v1/workspaces/*/claims/*/graph", (route) =>
    route.fulfill({ json: { claim: { id: CLAIM, title: "Sampling theorem" } } }),
  );
  await page.route("**/api/work-results/scope-premise-decision", (route) => {
    writes.push(route.request().postDataJSON());
    return route.fulfill({
      json: {
        decision: {
          condition_id: CHECK,
          condition_sha256: DIGEST,
          proposal_sha256: PROPOSAL_DIGEST,
          decision: "reject",
          reason: "Keep the original scope.",
          basis: SCOPE_PREMISE,
        },
      },
    });
  });
  await openResults(page);
  await page.getByRole("button", { name: /Reviewed draft/ }).press("Enter");
  const panel = page.getByRole("region", { name: "Proposed hypothesis" });
  await expect(panel.getByRole("link", { name: "Sampling theorem" })).toBeVisible();
  await panel.getByRole("textbox", { name: "Reason for your decision" }).fill("Keep the original scope.");
  expect(writes).toHaveLength(0);
  await panel.getByRole("button", { name: "Dismiss hypothesis" }).press("Enter");
  await expect(panel.getByText("You dismissed this hypothesis.")).toBeVisible();
  expect(writes).toEqual([
    { run_id: RUN, proposal_sha256: PROPOSAL_DIGEST, decision: "reject", reason: "Keep the original scope." },
  ]);
});

test("opening the original task from Work Results restores the exact second-page version, filter, and focus on return", async ({
  page,
}) => {
  const olderDigest = "8".repeat(64);
  const newer = {
    ...delivery,
    generation: 2,
    delivery_sha256: DIGEST,
    placement: { status: "unplaced", reason: "claim_binding_unavailable" },
  };
  const earlier = {
    ...delivery,
    generation: 1,
    delivery_sha256: olderDigest,
    placement: { status: "historical", reason: "superseded_by_rework" },
  };
  const canvasFields = { formal_verification: "not_recorded", adoption: "not_recorded", source_fidelity: "ready" };
  let includeNewer = true;

  await mockReads(page, (url) => {
    if (url.pathname.endsWith("/detail")) {
      return { available: true, original_available: true, item: newer };
    }
    if (url.pathname.endsWith("/delivery-placement-preview")) return { available: false };
    const counts: Record<string, number> = includeNewer ? { historical: 1, unplaced: 1 } : { historical: 1 };
    if (url.searchParams.has("cursor")) return resultPage(includeNewer ? [newer] : [], counts);
    return resultPage([earlier], counts, includeNewer ? "page-2" : null);
  });
  await page.route("**/api/project-canvas/work-results?*", (route) => {
    const url = new URL(route.request().url());
    const counts: Record<string, number> = includeNewer ? { historical: 1, unplaced: 1 } : { historical: 1 };
    if (url.searchParams.has("cursor")) {
      return route.fulfill({
        json: resultPage(includeNewer ? [{ ...newer, ...canvasFields }] : [], counts),
      });
    }
    return route.fulfill({
      json: resultPage([{ ...earlier, ...canvasFields }], counts, includeNewer ? "page-2" : null),
    });
  });
  await page.route(/\/api\/agent-work(?:\?task=[^/]+)?$/, (route) => {
    const task = {
      id: TASK,
      title: delivery.title,
      agent_id: "11000000-0000-4000-8000-000000000020",
      agent_name: delivery.agent_name,
      mode: "draft",
      status: "accepted",
      instructions: "Check the draft.",
      created_at: DATE,
      updated_at: DATE,
      generation: 2,
      predecessor_id: null,
      claim_id: null,
      delivery: { kind: "note", summary: "Draft summary", body: "Draft body", checks: [] },
      review: null,
    };
    const id = new URL(route.request().url()).searchParams.get("task");
    return route.fulfill({ json: id ? { task } : { tasks: [task], available: true } });
  });

  // 1. Work Results (#agent-work/results): load page 2, pick generation 2, open task, return via Back & breadcrumb.
  await openResults(page);
  await page.getByRole("button", { name: "Load more" }).click();
  const earlierRow = page.getByRole("button", { name: /Reviewed draft.*Historical/ });
  const newerRow = page.getByRole("button", { name: /Reviewed draft.*Unplaced/ });
  await newerRow.click();
  const detail = page.getByRole("region", { name: "Recorded version" });
  await detail.getByRole("link", { name: "Open Agent task" }).click();
  await expect(page).toHaveURL(new RegExp(`#agent-work/${TASK}$`));
  const breadcrumb = page.getByRole("navigation", { name: "Current location" }).getByRole("link", { name: "Results" });
  await expect(breadcrumb).toBeVisible();

  await page.goBack();
  await expect(page).toHaveURL(/#agent-work\/results$/);
  await expect(newerRow).toBeVisible();
  await expect(newerRow).toHaveAttribute("aria-pressed", "true");
  await expect(earlierRow).toHaveAttribute("aria-pressed", "false");
  await expect(newerRow).toBeFocused();
  await expect(detail).toBeVisible();
  // Direct close still returns focus to the restored row.
  await detail.getByRole("button", { name: "Close detail" }).click();
  await expect(detail).toHaveCount(0);
  await expect(newerRow).toBeFocused();

  // Reopen generation 2 and return through the Results breadcrumb.
  await newerRow.click();
  await detail.getByRole("link", { name: "Open Agent task" }).click();
  await breadcrumb.click();
  await expect(newerRow).toHaveAttribute("aria-pressed", "true");
  await expect(newerRow).toBeFocused();

  // 2. Map Results drawer: filter by Unplaced, load page 2, open task, return via Back.
  await page.goto("/#session=fixture");
  const canvas = page.locator(".project-canvas");
  await canvas.getByRole("button", { name: "Results", exact: true }).click();
  const results = canvas.getByRole("region", { name: "Results", exact: true });
  const filter = results.getByRole("combobox", { name: "Placement", exact: true });
  await filter.selectOption({ label: "Unplaced (1)" });
  await results.getByRole("button", { name: "Load more" }).click();
  const canvasNewer = results.getByRole("button", { name: /Reviewed draft.*Unplaced/ });
  await canvasNewer.click();
  const canvasDetail = results.getByRole("region", { name: "Recorded version" });
  await canvasDetail.getByRole("link", { name: "Open Agent task" }).click();
  await expect(page).toHaveURL(new RegExp(`#agent-work/${TASK}$`));

  await page.goBack();
  await expect(results).toBeVisible();
  await expect(filter).toHaveValue("unplaced");
  await expect(canvasNewer).toBeVisible();
  await expect(canvasNewer).toHaveAttribute("aria-pressed", "true");
  await expect(canvasNewer).toBeFocused();
  await expect(canvasDetail).toBeVisible();

  // 3. When generation 2 disappears before returning, explain the loss of selection without selecting generation 1.
  await canvasDetail.getByRole("link", { name: "Open Agent task" }).click();
  await expect(breadcrumb).toBeVisible();
  includeNewer = false;
  await page.goBack();
  const notice = results.getByText("The previously selected delivery version is no longer available in this list.");
  await expect(notice).toBeVisible();
  await expect(notice).toBeFocused();
  await expect(results.getByRole("region", { name: "Recorded version" })).toHaveCount(0);
  await expect(results.getByRole("button", { name: /Reviewed draft.*Historical/ })).toHaveAttribute(
    "aria-pressed",
    "false",
  );
});
