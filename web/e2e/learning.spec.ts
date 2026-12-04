import { expect, test } from "@playwright/test";
import type { EvidenceDetail } from "../src/api/workResults";
import { learningHref } from "../src/shell/route";
import type { GraphSnapshot } from "../src/workbench/types";
import { openDestination } from "./navigation";

const WORKSPACE = "10000000-0000-4000-8000-000000000001";
const CLAIM = "20000000-0000-4000-8000-000000000001";
const STATEMENT = "30000000-0000-4000-8000-000000000001";
const CHECK = "40000000-0000-4000-8000-000000000001";
const EVIDENCE = "50000000-0000-4000-8000-000000000001";
const OTHER_CHECK = "40000000-0000-4000-8000-000000000002";
const TOPIC = `goal:${CLAIM}`;
const RESULT = `lean:${CHECK}`;
const HISTORICAL_WORDING = "The exact wording recorded in the historical proof statement.";
const LEAN_TYPE = "∀ p q : Prop, p ∧ q → q ∧ p";
const DATE = "2026-11-01T12:10:01Z";
const DIGEST = "a".repeat(64);
const claim = { id: CLAIM, title: "Conjunction symmetry", status: "proved", domain: "lean-core" };

const graph: GraphSnapshot = {
  claim: { ...claim, statement_id: STATEMENT },
  focus_id: TOPIC,
  nodes: [
    { id: TOPIC, kind: "goal", title: claim.title, formalization: LEAN_TYPE, status: "proved" },
    { id: "shared", kind: "hypothesis", title: "Shared prerequisite", status: "approved" },
    {
      id: "left",
      kind: "local_lemma",
      title: "Left projection",
      status: "verified",
      formalization: "p ∧ q → p",
      reference: { verification_attempt_id: OTHER_CHECK },
    },
    { id: "right", kind: "local_lemma", title: "Right projection", status: "verified", formalization: "p ∧ q → q" },
    { id: "stale", kind: "local_lemma", title: "Prior projection", status: "needs_recheck" },
    { id: "planned", kind: "obligation", title: "Alternate construction", status: "open" },
    { id: "manual", kind: "library", title: "Related theorem", status: "approved" },
    {
      id: RESULT,
      kind: "evidence",
      citation: "Fixture.andSymm",
      status: "needs_recheck",
      verification_status: "verified",
      formalization: LEAN_TYPE,
      reference: { check_id: CHECK, evidence_id: EVIDENCE },
    },
  ],
  edges: [
    { source: "shared", target: "left", kind: "actual", relation: "observed_binder" },
    { source: "shared", target: "right", kind: "actual", relation: "observed_binder" },
    { source: "left", target: RESULT, kind: "actual" },
    { source: "right", target: RESULT, kind: "actual" },
    { source: RESULT, target: TOPIC, kind: "actual", relation: "proof" },
    { source: "shared", target: TOPIC, kind: "scope" },
    { source: "planned", target: TOPIC, kind: "planned" },
    { source: "stale", target: "planned", kind: "planned", relation: "stale_candidate" },
    { source: "manual", target: TOPIC, kind: "manual" },
  ],
};

const historical: EvidenceDetail = {
  available: true,
  receipt: {
    evidence_id: EVIDENCE,
    claim_id: CLAIM,
    contract_sha256: DIGEST,
    issuance_sha256: "b".repeat(64),
    issued_at: DATE,
    kind: "lean",
    verdict: "verified",
    diff_status: "exact",
    review_status: "approved",
    needs_recheck: true,
    artifact_sha256: "c".repeat(64),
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
  },
  frozen_scope: {
    title: "Historical conjunction proof",
    statement: HISTORICAL_WORDING,
    effective_status: "superseded",
    hypotheses: [],
    conclusion: null,
  },
  check: {
    id: CHECK,
    sha256: "d".repeat(64),
    statement_id: STATEMENT,
    statement_sha256: DIGEST,
    statement_version: 2,
    target: "goal",
    recorded_at: DATE,
    statement_type: LEAN_TYPE,
    actual_type: LEAN_TYPE,
  },
};

for (const colorScheme of ["light", "dark"] as const) {
  test(`Learning follows recorded proof branches and restores the exact selection in ${colorScheme}`, async ({
    page,
  }) => {
    await page.setViewportSize({ width: 640, height: 460 });
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    await page.route("**/api/inbox", (route) =>
      route.fulfill({ json: { items: [], review_identity: { workspace_id: WORKSPACE } } }),
    );
    const claims = `/api/v1/workspaces/${WORKSPACE}/claims`;
    await page.route("**/api/project-canvas/claims", (route) => route.fulfill({ json: { claims: [claim] } }));
    await page.route(`**${claims}/${CLAIM}/graph`, (route) => {
      expect(route.request().method()).toBe("GET");
      return route.fulfill({ json: graph });
    });
    let denied = false;
    const evidenceReads: string[] = [];
    await page.route("**/api/work-results/evidence/detail?*", (route) => {
      expect(route.request().method()).toBe("GET");
      evidenceReads.push(new URL(route.request().url()).searchParams.get("evidence") ?? "");
      return denied
        ? route.fulfill({ status: 403, json: { error: "Research record unavailable." } })
        : route.fulfill({ json: historical });
    });

    await page.goto("/#session=fixture");
    await openDestination(page, "Learning");
    const overview = page.getByRole("region", { name: "Proof overview" });
    const detail = page.locator("#node-detail");
    const canvas = overview.getByRole("application");
    await expect(canvas.getByRole("button", { name: /^Conjunction symmetry,/ })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await expect(canvas.getByRole("button", { name: /^Resize / })).toHaveCount(0);
    const legend = overview.getByRole("list", { name: "Graph relationships" });
    await expect(legend.getByRole("listitem")).toHaveText([
      "Recorded proof dependency",
      "Frozen scope",
      "Planned route",
      "Stale candidate",
      "Manual map link",
    ]);
    const boxes = await overview.evaluate((element) => {
      const detailBox = document.getElementById("node-detail")!.getBoundingClientRect();
      const overviewBox = element.getBoundingClientRect();
      return { overviewBottom: overviewBox.bottom, detailTop: detailBox.top };
    });
    expect(boxes.detailTop).toBeGreaterThanOrEqual(boxes.overviewBottom);

    await detail.getByRole("link", { name: "Alternate construction" }).press("Enter");
    await expect(detail.locator('[data-relation="stale"]')).toContainText("Prior projection");
    await expect(detail.locator('[data-relation="actual"]')).toHaveCount(0);
    await expect(canvas.locator('.graph-edge[data-edge-kind="actual"][data-emphasis="strong"]')).toHaveCount(0);
    await page.goBack();

    const resultNode = canvas.getByRole("button", { name: /^andSymm,/ });
    await resultNode.focus();
    await resultNode.press("Enter");
    await expect(resultNode).toHaveAttribute("aria-pressed", "true");
    const initialSelection = page.url();
    const upstream = detail.locator(".learning-relations").first().locator('[data-relation="actual"]');
    await expect(upstream.getByRole("link")).toHaveText(["Left projection", "Right projection"]);
    await upstream.getByRole("link", { name: "Left projection" }).press("Enter");
    await expect(detail.getByRole("heading", { name: "Left projection" })).toBeFocused();
    await expect(detail.getByText("p ∧ q → p")).toBeVisible();
    await expect(detail.getByRole("link", { name: "Open verification evidence" })).toHaveCount(0);
    await detail.getByRole("link", { name: "Shared prerequisite" }).press("Enter");
    await expect(detail.getByRole("heading", { name: "Shared prerequisite" })).toBeFocused();
    await expect(detail.locator('[data-relation="actual"]').getByRole("link")).toHaveText([
      "Left projection",
      "Right projection",
    ]);
    await page.goBack();
    await page.goBack();
    await expect(page).toHaveURL(initialSelection);
    await expect(resultNode).toHaveAttribute("aria-pressed", "true");

    const openEvidence = detail.getByRole("link", { name: "Open verification evidence" });
    await openEvidence.press("Enter");
    const receipt = page.getByRole("region", { name: "Recorded version" });
    await expect(receipt.getByText(HISTORICAL_WORDING)).toBeVisible();
    await expect(receipt.getByText(LEAN_TYPE)).toBeVisible();
    const receiptId = receipt.getByText(EVIDENCE, { exact: true });
    await expect(receiptId).toBeHidden();
    await expect(receipt.getByText("Historical", { exact: true })).toBeVisible();
    await expect(receipt).toBeFocused();
    await receipt.locator("details").filter({ hasText: EVIDENCE }).locator("summary").click();
    await expect(receiptId).toBeVisible();
    expect(evidenceReads).toEqual([EVIDENCE]);

    await page.goBack();
    await expect(page).toHaveURL(initialSelection);
    await expect(resultNode).toHaveAttribute("aria-pressed", "true");
    await expect(overview).toBeFocused();
    expect(new URL(page.url()).hash).toBe(learningHref({ claimId: CLAIM, nodeId: RESULT }));
    denied = true;
    await openEvidence.press("Enter");
    await expect(receipt.getByRole("alert")).toBeVisible();
    await expect(receipt.getByText(HISTORICAL_WORDING)).toHaveCount(0);
    expect(evidenceReads).toEqual([EVIDENCE, EVIDENCE]);
  });
}
