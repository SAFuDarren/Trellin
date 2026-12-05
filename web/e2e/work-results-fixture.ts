import type {
  DeliveryPlacementReceipt,
  DeliveryPreview,
  DeliveryResult,
  EvidenceDetail,
  PremisePreview,
} from "../src/api/workResults";

const SOURCE = "10000000-0000-4000-8000-000000000002";
const SEARCH = "10000000-0000-4000-8000-000000000003";
const ASSESSMENT = "10000000-0000-4000-8000-000000000004";
const UNCOMPARED = "10000000-0000-4000-8000-000000000005";

export const LEAN_TYPE = "∀ p : Prop, p → p";
export const SEARCH_SCOPE = "Fixture index, searched for propositional reflexivity";

export const WORKSPACE = "10000000-0000-4000-8000-000000000001";
export const TASK = "20000000-0000-4000-8000-000000000001";
export const RUN = "30000000-0000-4000-8000-000000000001";
export const REVIEW = "40000000-0000-4000-8000-000000000001";
export const CLAIM = "50000000-0000-4000-8000-000000000001";
export const OFFER = "60000000-0000-4000-8000-000000000001";
export const CHECK = "80000000-0000-4000-8000-000000000001";
export const DIGEST = "a".repeat(64);
export const DATE = "2026-11-01T12:10:01Z";
export const NODE = `lean:${CHECK}`;
export const TARGET = { claim_id: CLAIM, contract_sha256: DIGEST, node_id: NODE };
export const TARGET_LINK = `#workbench/claim/${CLAIM}/node/${encodeURIComponent(NODE)}`;
export const PIN = { source_id: WORKSPACE, reference_id: SOURCE, sha256: "f".repeat(64) };
export const PROPOSAL_DIGEST = "1".repeat(64);

const accepted = { task_id: TASK, generation: 2, delivery_sha256: "b".repeat(64) };
export const REVIEW_DELIVERY = { task_id: REVIEW, generation: 1, delivery_sha256: "e".repeat(64) };
const proposal = {
  kind: "contextual_attachment" as const,
  target: TARGET,
  delivery: accepted,
  basis: { run_id: RUN, offer_id: OFFER, proof_note: { claim_id: CLAIM, node_id: NODE, draft_revision: REVIEW } },
};
export const REVIEWED_DELIVERY: DeliveryResult = {
  ...accepted,
  title: "Reviewed draft",
  agent_name: "Fixture agent",
  mode: "draft",
  status: "accepted",
  delivered_at: DATE,
  placement: { status: "unplaced", reason: "claim_binding_unavailable" },
  review: null,
  predecessor: null,
  squad: { run_id: RUN, offer_id: OFFER, stage: "rework", verdict: null, outcome: "passed" },
};
export const DELIVERY_PREVIEW = {
  available: true,
  run: { id: RUN, offer_id: OFFER },
  delivery: accepted,
  accepting_review: REVIEW_DELIVERY,
  placement: { status: "candidate", reason: "recorded_proof_note" },
  proposal,
  candidate_inputs: [PIN],
  proposal_sha256: PROPOSAL_DIGEST,
  formal_verification: "not_recorded",
  adoption: "not_recorded",
} satisfies DeliveryPreview;

type PlacementAction = Pick<DeliveryPlacementReceipt, "run_id" | "action_id" | "decision" | "proposal_sha256">;

export function recordedPlacement(action: PlacementAction): DeliveryPlacementReceipt {
  return {
    ...action,
    claim_id: CLAIM,
    recorded_at: DATE,
    basis: { proposal, accepting_review: REVIEW_DELIVERY, inputs: [PIN] },
  };
}

export function decidedPreview(decision: DeliveryPlacementReceipt): DeliveryPreview {
  return {
    ...DELIVERY_PREVIEW,
    placement: { ...DELIVERY_PREVIEW.placement, status: decision.decision === "attach" ? "attached" : "dismissed" },
    proposal: null,
    proposal_sha256: null,
    candidate_inputs: undefined,
    decision,
  };
}

export function placedDelivery(receipt: DeliveryPlacementReceipt): DeliveryResult {
  const { run_id, action_id, decision } = receipt;
  return {
    ...REVIEWED_DELIVERY,
    placement: decidedPreview(receipt).placement,
    placement_decision: { run_id, action_id, decision, target: TARGET },
  };
}

export function resultReviewMetadata(
  evidenceId: string,
  date: string,
): Required<Pick<EvidenceDetail, "source_fidelity" | "literature">> {
  const source = {
    id: SOURCE,
    identifier: "doi:10.1234/fixture",
    title: "Compared fixture source",
    locator: "Lemma 2",
    excerpt: "The synthetic lemma assumes an additional proposition.",
    retired: true,
    confirmed_by: "Fixture reviewer",
    confirmed_at: date,
    recorded_at: date,
    source_sha256: "a".repeat(64),
    archive_sha256: "b".repeat(64),
  };
  const review = {
    id: ASSESSMENT,
    scope: "claim",
    evidence_id: null,
    assessment: "not_found",
    status: "superseded",
    search_scope: SEARCH_SCOPE,
    comparison: null,
    actor_ref: "Fixture reviewer",
    recorded_at: date,
    search_ids: [SEARCH],
    source_ids: [],
  };

  return {
    source_fidelity: { status: "not_recorded" },
    literature: {
      available: true,
      claim_sources: [source, { ...source, id: UNCOMPARED, title: "Uncompared fixture source", retired: false }],
      reviews: [
        {
          ...review,
          id: "10000000-0000-4000-8000-000000000006",
          scope: "evidence",
          evidence_id: evidenceId,
          assessment: "distinct",
          status: "needs_review",
          comparison: "The compared original has one more premise.",
          source_ids: [SOURCE],
        },
        review,
      ],
    },
  };
}

export const SCOPE_PREMISE = {
  kind: "scope_premise",
  version: 1,
  statement: {
    wording: "The sample is finite.",
    lean: "Finite Sample",
    question: "Does finiteness belong in the assumptions?",
    impact: "The revised claim would cover finite samples.",
  },
  target: { claim_id: CLAIM, goal_id: CLAIM, node_id: "goal:" + CLAIM, contract_sha256: DIGEST, frame_sha256: DIGEST },
  basis: {
    workspace_id: WORKSPACE,
    run_id: RUN,
    offer_id: OFFER,
    delivery: accepted,
    accepting_review: REVIEW_DELIVERY,
  },
  relation: {
    kind: "proposed_scope_premise",
    source: "proposed-hypothesis:" + accepted.delivery_sha256,
    target: "proposed-revision:" + DIGEST,
  },
} satisfies NonNullable<PremisePreview["proposal"]>;
export const SCOPE_PREVIEW = {
  available: true,
  run: { id: RUN, offer_id: OFFER },
  delivery: accepted,
  accepting_review: REVIEW_DELIVERY,
  proposal: SCOPE_PREMISE,
  proposal_sha256: PROPOSAL_DIGEST,
  decision: null,
  placement: { status: "candidate", reason: "reviewed_scope_premise" },
} satisfies PremisePreview;
