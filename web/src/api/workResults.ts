import { replaceEqualDeep, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, api } from "./client";
import { workspaceId as isUuid } from "./workspaceEvents";

export type ResultsScope = { session: string; workspace?: string };

type Placement = { status: string; reason: string };

export type Page<T> = {
  available: boolean;
  items: T[];
  counts: Record<string, number>;
  page: { limit: number; has_more: boolean; next_cursor: string | null };
};

type DeliveryReceipt = { task_id: string; generation: number; delivery_sha256: string };
type Target = { claim_id: string; contract_sha256: string; node_id: string };
type ProofNote = { claim_id: string; node_id: string; draft_revision: string };
type InputPin = { source_id: string; reference_id: string; sha256: string };

export type DeliveryResult = DeliveryReceipt & {
  title: string;
  agent_name: string;
  archived_workspace_id?: string;
  mode: string;
  status: string;
  delivered_at: string | null;
  review: { id: string; delivery_sha256: string; decision: string; reviewed_at: string } | null;
  placement: Placement;
  predecessor: DeliveryReceipt | null;
  squad?: { run_id: string; offer_id: string; stage: string; verdict: string | null; outcome: string | null };
  placement_decision?: { run_id: string; action_id: string; decision: string; target: Target };
};

export type CanvasDelivery = DeliveryResult & {
  placement_decision?: NonNullable<DeliveryResult["placement_decision"]> & { target_claim_status: string | null };
  source_fidelity: string;
  formal_verification: "not_recorded";
  adoption: "not_recorded";
};

export type EvidenceReceipt = {
  evidence_id: string;
  claim_id: string;
  contract_sha256: string;
  issuance_sha256: string | null;
  issued_at: string;
  kind: string;
  verdict: string;
  diff_status: string;
  review_status: string;
  needs_recheck: boolean;
  artifact_sha256: string;
  attempt_id: string | null;
  audit_attempt_id: string | null;
  verification_attempt_id: string | null;
  verifier_name: string | null;
  verifier_version: string | null;
  lean_check_id: string | null;
  review_id: string | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  placement: Placement & { node_id: string | null };
};

type LiteratureReview = {
  id: string;
  evidence_id: string | null;
  assessment: string;
  recorded_at: string;
  actor_ref: string;
  scope: string;
  status: string;
  search_scope: string | null;
  comparison: string | null;
  source_ids: string[];
  search_ids: string[];
};

export type ResultLiterature = {
  available: boolean;
  reviews: LiteratureReview[];
  claim_sources: {
    id: string;
    source_sha256: string;
    archive_sha256: string | null;
    recorded_at: string;
    identifier: string | null;
    title: string | null;
    locator: string | null;
    excerpt: string | null;
    confirmed_by: string | null;
    confirmed_at: string | null;
    retired: boolean;
  }[];
};

export type EvidenceDetail = {
  available: boolean;
  receipt: EvidenceReceipt | null;
  frozen_scope?: {
    title: string;
    statement: string | null;
    effective_status: string;
    hypotheses: { label: string; statement: string }[] | null;
    conclusion: { statement: string } | null;
  } | null;
  check?: {
    id: string;
    sha256: string;
    statement_id: string;
    statement_sha256: string;
    statement_version: number;
    target: string | null;
    recorded_at: string | null;
    statement_type: string | null;
    actual_type: string | null;
  } | null;
  source_fidelity?: { status: string } | null;
  literature?: ResultLiterature | null;
};

export type Offer = {
  id: string;
  direction: { title: string; claim_id: string | null };
};

type EvidencePreview = {
  offer: { id: string; claim_id: string | null; inputs: InputPin[]; proof_note: ProofNote | null };
  evidence_id: string;
  receipt: EvidenceReceipt | null;
  placement: Placement;
  proposal: (Target & { offer_id: string; evidence_id: string }) | null;
};

type DeliveryProposal = {
  kind: "contextual_attachment";
  target: Target;
  delivery: DeliveryReceipt;
  basis: { offer_id: string; run_id: string; proof_note: ProofNote | null };
};

type DeliveryPlacementBasis = {
  proposal: DeliveryProposal;
  accepting_review: DeliveryReceipt;
  inputs: InputPin[];
};

export type DeliveryPlacementChoice = "attach" | "dismiss";

type DeliveryPlacementAction = {
  run_id: string;
  action_id: string;
  decision: DeliveryPlacementChoice;
  proposal_sha256: string;
};

export type DeliveryPlacementReceipt = DeliveryPlacementAction & {
  claim_id: string;
  recorded_at: string;
  basis: DeliveryPlacementBasis;
};

export type DeliveryPreview = {
  available: boolean;
  run: { id: string; offer_id: string } | null;
  delivery: DeliveryReceipt | null;
  accepting_review: DeliveryReceipt | null;
  placement: Placement;
  proposal: DeliveryProposal | null;
  proposal_sha256?: string | null;
  candidate_inputs?: InputPin[];
  decision?: DeliveryPlacementReceipt | null;
  formal_verification: string;
  adoption: string;
};

const ROOT = "/api/work-results";
const PAGE_SIZE = 25;
const SHA256 = /^[0-9a-f]{64}$/;
const queryScope = ({ session, workspace }: ResultsScope) => ["work-results", session, workspace];
const params = (values: Record<string, string>) => "?" + new URLSearchParams(values).toString();
const exact = () => new ApiError(409, "results.record_changed");

function sameDelivery(expected: DeliveryReceipt, received?: DeliveryReceipt | null) {
  return (
    received?.task_id === expected.task_id &&
    received.generation === expected.generation &&
    received.delivery_sha256 === expected.delivery_sha256
  );
}

function sameTarget(expected: Target, received: Target) {
  return (
    expected.node_id === received.node_id &&
    expected.claim_id === received.claim_id &&
    expected.contract_sha256 === received.contract_sha256
  );
}

function sameProofNote(expected: ProofNote | null, received: ProofNote | null) {
  if (!expected || !received) return expected === received;
  return (
    expected.claim_id === received.claim_id &&
    expected.node_id === received.node_id &&
    expected.draft_revision === received.draft_revision
  );
}

function samePlacementBasis(expected: DeliveryPlacementBasis, received: DeliveryPlacementBasis) {
  const { proposal, inputs, accepting_review } = received;
  return (
    proposal.kind === expected.proposal.kind &&
    sameTarget(expected.proposal.target, proposal.target) &&
    sameDelivery(expected.proposal.delivery, proposal.delivery) &&
    proposal.basis.run_id === expected.proposal.basis.run_id &&
    proposal.basis.offer_id === expected.proposal.basis.offer_id &&
    sameProofNote(expected.proposal.basis.proof_note, proposal.basis.proof_note) &&
    sameDelivery(expected.accepting_review, accepting_review) &&
    inputs.length === expected.inputs.length &&
    expected.inputs.every((pin, index) => {
      const receivedPin = inputs[index];
      return (
        pin.reference_id === receivedPin?.reference_id &&
        pin.source_id === receivedPin.source_id &&
        pin.sha256 === receivedPin.sha256
      );
    })
  );
}

function matchesDeliveryProposal(
  proposal: DeliveryProposal,
  selected: DeliveryResult,
  run: NonNullable<DeliveryPreview["run"]>,
) {
  const note = proposal.basis.proof_note;
  return (
    proposal.kind === "contextual_attachment" &&
    SHA256.test(proposal.target.contract_sha256) &&
    sameDelivery(selected, proposal.delivery) &&
    proposal.basis.run_id === run.id &&
    proposal.basis.offer_id === run.offer_id &&
    proposal.target.node_id === (note?.node_id ?? `goal:${proposal.target.claim_id}`) &&
    (!note || note.claim_id === proposal.target.claim_id)
  );
}

function matchesDeliveryPlacement(
  receipt: DeliveryPlacementReceipt,
  selected: DeliveryResult,
  run: NonNullable<DeliveryPreview["run"]>,
) {
  const known = selected.placement_decision;
  return (
    receipt.run_id === run.id &&
    receipt.claim_id === receipt.basis.proposal.target.claim_id &&
    matchesDeliveryProposal(receipt.basis.proposal, selected, run) &&
    (!known ||
      (known.run_id === receipt.run_id &&
        known.action_id === receipt.action_id &&
        known.decision === receipt.decision &&
        sameTarget(known.target, receipt.basis.proposal.target)))
  );
}

function sameEvidence(expected: EvidenceReceipt, received?: EvidenceReceipt | null) {
  return (
    received?.evidence_id === expected.evidence_id &&
    received.claim_id === expected.claim_id &&
    received.contract_sha256 === expected.contract_sha256 &&
    received.issuance_sha256 === expected.issuance_sha256 &&
    received.artifact_sha256 === expected.artifact_sha256
  );
}

export function deliveryKey(item: DeliveryReceipt) {
  return [item.task_id, item.generation, item.delivery_sha256].join("/");
}

export function evidenceKey(item: EvidenceReceipt) {
  return [item.evidence_id, item.claim_id, item.contract_sha256, item.issuance_sha256, item.artifact_sha256].join("/");
}

function usePages<T>(scope: ResultsScope, path = "", root = ROOT) {
  return useInfiniteQuery({
    queryKey: [...queryScope(scope), path, "pages", root],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      api<Page<T>>(
        scope.session,
        root + path + params({ limit: String(PAGE_SIZE), ...(pageParam ? { cursor: pageParam } : {}) }),
        { signal },
      ),
    getNextPageParam: (last) => (last.page.has_more ? (last.page.next_cursor ?? undefined) : undefined),
    retry: false,
  });
}

export const useCanvasDeliveries = (scope: ResultsScope) =>
  usePages<CanvasDelivery>(scope, "", "/api/project-canvas/work-results");
export const useDeliveries = (scope: ResultsScope) => usePages<DeliveryResult>(scope);
export const useEvidenceResults = (scope: ResultsScope) => usePages<EvidenceReceipt>(scope, "/evidence");

export function useDeliveryResult(scope: ResultsScope, selected: DeliveryResult) {
  const run = selected.squad?.run_id ?? selected.placement_decision?.run_id;
  return useQuery({
    queryKey: [...queryScope(scope), "delivery-detail", deliveryKey(selected), selected.archived_workspace_id, run],
    queryFn: async ({ signal }) => {
      const current = await api<{
        available: boolean;
        item: DeliveryResult | null;
        original_available?: boolean;
        awaiting_human_review?: boolean;
      }>(scope.session, ROOT + "/detail" + params({ task: selected.task_id }), { signal }).catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      });
      if (current && !current.available) return null;
      if (current?.item && sameDelivery(selected, current.item)) {
        if (selected.archived_workspace_id === current.item.archived_workspace_id) {
          return {
            item: current.item,
            originalAvailable: current.original_available,
            awaitingHumanReview: current.original_available === true && current.awaiting_human_review === true,
          };
        }
        // Earlier detail responses omitted the archive binding. Keep only the listed historical receipt.
        if (
          selected.archived_workspace_id &&
          !current.item.archived_workspace_id &&
          current.original_available === undefined
        ) {
          return { item: selected, originalAvailable: undefined };
        }
      }
      // The task endpoint reads the current generation. The recorded run can still carry the selected receipt.
      if (run) {
        const recorded = await api<{
          run: { id: string; archived_workspace_id?: string } | null;
          items: DeliveryResult[];
        }>(scope.session, ROOT + "/squad-run" + params({ run }), { signal });
        const item =
          recorded.run?.id === run && selected.archived_workspace_id === recorded.run.archived_workspace_id
            ? recorded.items.find((item) => sameDelivery(selected, item))
            : undefined;
        if (item) return { item, originalAvailable: undefined };
      }
      throw exact();
    },
    retry: false,
  });
}

export function useEvidenceResult(scope: ResultsScope, selected: EvidenceReceipt | string) {
  const expected = typeof selected === "string" ? null : selected;
  const id = typeof selected === "string" ? selected : selected.evidence_id;
  return useQuery({
    queryKey: [...queryScope(scope), "evidence-detail", expected ? evidenceKey(expected) : id],
    queryFn: async ({ signal }) => {
      const detail = await api<EvidenceDetail>(scope.session, ROOT + "/evidence/detail" + params({ evidence: id }), {
        signal,
      });
      if (!detail.available) return null;
      const { receipt } = detail;
      if (receipt?.evidence_id !== id || (expected && !sameEvidence(expected, receipt))) {
        throw expected ? exact() : new ApiError(409, "results.evidence_link_mismatch");
      }
      return { ...detail, receipt };
    },
    retry: false,
  });
}

export function useWorkOffers(scope: ResultsScope) {
  const workspace = scope.workspace;
  return useQuery({
    queryKey: [...queryScope(scope), "offers"],
    queryFn: ({ signal }) =>
      api<{ items: Offer[] }>(scope.session, `/api/v1/workspaces/${encodeURIComponent(workspace!)}/research-issues`, {
        signal,
      }),
    enabled: Boolean(workspace),
    retry: false,
  });
}

export function useDeliveryPlacementPreview(scope: ResultsScope, selected: DeliveryResult) {
  const run = selected.squad?.run_id ?? selected.placement_decision?.run_id;
  const offer = selected.squad?.offer_id;
  return useQuery({
    queryKey: [...queryScope(scope), "delivery-preview", deliveryKey(selected), run, offer],
    queryFn: async ({ signal }) => {
      if (!run) throw exact();
      const preview = await api<DeliveryPreview>(
        scope.session,
        ROOT + "/delivery-placement-preview" + params({ run }),
        { signal },
      );
      if (!preview.available) return preview;
      const { delivery, proposal, decision } = preview;
      if (
        preview.run?.id !== run ||
        (offer && preview.run.offer_id !== offer) ||
        (delivery && !sameDelivery(selected, delivery)) ||
        (proposal &&
          (preview.placement.status !== "candidate" ||
            !preview.accepting_review ||
            !sameDelivery(selected, delivery) ||
            !matchesDeliveryProposal(proposal, selected, preview.run))) ||
        (selected.placement_decision && !decision) ||
        (decision && !matchesDeliveryPlacement(decision, selected, preview.run))
      )
        throw exact();
      return preview;
    },
    enabled: Boolean(selected.placement_decision),
    refetchOnMount: "always",
    retry: false,
    gcTime: 0,
  });
}

export function deliveryPlacementCandidate(preview: DeliveryPreview | undefined) {
  if (
    !preview?.available ||
    preview.placement.status !== "candidate" ||
    !preview.proposal ||
    !preview.accepting_review ||
    preview.decision ||
    !preview.proposal_sha256 ||
    !SHA256.test(preview.proposal_sha256) ||
    !Array.isArray(preview.candidate_inputs) ||
    !preview.candidate_inputs.every((pin) => pin?.source_id && pin.reference_id && SHA256.test(pin.sha256))
  )
    return null;
  return {
    proposal_sha256: preview.proposal_sha256,
    basis: { proposal: preview.proposal, accepting_review: preview.accepting_review, inputs: preview.candidate_inputs },
  };
}

export function useDeliveryPlacementDecision(scope: ResultsScope, selected: DeliveryResult) {
  const client = useQueryClient();
  const run = selected.squad?.run_id ?? selected.placement_decision?.run_id;
  return useMutation({
    mutationFn: async ({ request, basis }: { request: DeliveryPlacementAction; basis: DeliveryPlacementBasis }) => {
      const { decision } = await api<{ decision: DeliveryPlacementReceipt }>(
        scope.session,
        ROOT + "/delivery-placement-decision",
        { data: request },
      );
      if (
        decision.run_id !== request.run_id ||
        decision.claim_id !== basis.proposal.target.claim_id ||
        decision.action_id !== request.action_id ||
        decision.decision !== request.decision ||
        decision.proposal_sha256 !== request.proposal_sha256 ||
        !samePlacementBasis(basis, decision.basis)
      )
        throw new ApiError(200, "results.record_changed");
      return decision;
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: [...queryScope(scope), "", "pages"] });
      void client.invalidateQueries({
        queryKey: [...queryScope(scope), "delivery-detail", deliveryKey(selected), selected.archived_workspace_id, run],
      });
    },
    retry: false,
  });
}

type ScopePremise = {
  kind: "scope_premise";
  version: 1;
  statement: { wording: string; lean: string; question: string; impact: string };
  target: Target & { goal_id: string; frame_sha256: string };
  basis: {
    workspace_id: string;
    run_id: string;
    offer_id: string;
    delivery: DeliveryReceipt;
    accepting_review: DeliveryReceipt;
  };
  relation: { kind: "proposed_scope_premise"; source: string; target: string };
};

export type PremiseChoice = "revise" | "reject";
type PremiseDecision = {
  condition_id: string;
  condition_sha256: string;
  proposal_sha256: string;
  decision: PremiseChoice;
  reason: string;
  basis: ScopePremise;
  revised_claim_id?: string;
  version_id?: string;
  relation?: { kind: "scope"; source: string; target: string };
};
export type PremisePreview = {
  available: boolean;
  run: { id: string; offer_id: string; archived_workspace_id?: string } | null;
  delivery: DeliveryReceipt | null;
  accepting_review: DeliveryReceipt | null;
  placement: Placement;
  proposal: ScopePremise | null;
  decision: PremiseDecision | null;
  proposal_sha256: string | null;
};

function validPremiseDecision(receipt: PremiseDecision) {
  if (!isUuid(receipt.condition_id) || !SHA256.test(receipt.condition_sha256) || !SHA256.test(receipt.proposal_sha256))
    return false;
  if (receipt.decision === "reject") return !receipt.revised_claim_id && !receipt.version_id && !receipt.relation;
  return (
    receipt.decision === "revise" &&
    isUuid(receipt.revised_claim_id) &&
    isUuid(receipt.version_id) &&
    receipt.revised_claim_id !== receipt.basis.target.claim_id &&
    receipt.relation?.kind === "scope" &&
    receipt.relation.source === "item:" + receipt.version_id &&
    receipt.relation.target === "goal:" + receipt.revised_claim_id
  );
}

export type PremiseSelection = DeliveryReceipt &
  Pick<DeliveryResult, "squad" | "archived_workspace_id"> & {
    placement?: { reason: string };
    acceptingReview?: DeliveryReceipt;
    approvedTarget?: Omit<ScopePremise["target"], "node_id">;
  };

export function useScopePremise(scope: ResultsScope, selected: PremiseSelection) {
  const squad = selected.squad;
  const receiptKey = [...queryScope(scope), "scope-premise", deliveryKey(selected), squad?.run_id, squad?.offer_id];
  const queryKey = [
    ...receiptKey,
    selected.acceptingReview && deliveryKey(selected.acceptingReview),
    selected.approvedTarget,
  ];
  const client = useQueryClient();
  const preview = useQuery({
    queryKey,
    retry: false,
    gcTime: 0,
    refetchOnMount: "always",
    enabled: Boolean(
      scope.workspace &&
        squad?.outcome === "passed" &&
        ["execute", "rework"].includes(squad.stage) &&
        selected.placement?.reason !== "superseded_by_rework",
    ),
    queryFn: async ({ signal }) => {
      const result = await api<PremisePreview>(
        scope.session,
        ROOT + "/scope-premise-preview" + params({ run: squad!.run_id }),
        { signal },
      );
      if (!result.available) return null;
      const { run, delivery, accepting_review, proposal, decision } = result;
      if (
        run?.id !== squad!.run_id ||
        run.offer_id !== squad!.offer_id ||
        (run.archived_workspace_id ?? scope.workspace) !== (selected.archived_workspace_id ?? scope.workspace) ||
        (delivery && !sameDelivery(selected, delivery)) ||
        (selected.acceptingReview && !sameDelivery(selected.acceptingReview, accepting_review))
      )
        throw exact();
      const item = proposal ?? decision?.basis;
      if (
        item &&
        (!sameDelivery(selected, delivery) ||
          !accepting_review ||
          (selected.approvedTarget &&
            (item.target.claim_id !== selected.approvedTarget.claim_id ||
              item.target.goal_id !== selected.approvedTarget.goal_id ||
              item.target.frame_sha256 !== selected.approvedTarget.frame_sha256 ||
              item.target.contract_sha256 !== selected.approvedTarget.contract_sha256)) ||
          item.kind !== "scope_premise" ||
          item.version !== 1 ||
          item.basis.run_id !== run.id ||
          item.basis.offer_id !== run.offer_id ||
          item.basis.workspace_id !== (run.archived_workspace_id ?? scope.workspace) ||
          !sameDelivery(selected, item.basis.delivery) ||
          !sameDelivery(accepting_review, item.basis.accepting_review) ||
          !isUuid(item.target.claim_id) ||
          !isUuid(item.target.goal_id) ||
          item.target.node_id !== "goal:" + item.target.claim_id ||
          !SHA256.test(item.target.contract_sha256) ||
          !SHA256.test(item.target.frame_sha256) ||
          item.relation.kind !== "proposed_scope_premise" ||
          item.relation.source !== "proposed-hypothesis:" + selected.delivery_sha256)
      )
        throw exact();
      if (
        proposal &&
        (decision ||
          run.archived_workspace_id ||
          result.placement.status !== "candidate" ||
          !result.proposal_sha256 ||
          !SHA256.test(result.proposal_sha256))
      )
        throw exact();
      if (decision && !validPremiseDecision(decision)) throw exact();
      return result;
    },
  });
  const mutation = useMutation({
    retry: false,
    mutationFn: async ({
      candidate,
      choice,
      reason,
    }: {
      candidate: PremisePreview;
      choice: PremiseChoice;
      reason: string;
    }) => {
      if (
        !candidate.proposal ||
        !candidate.run ||
        candidate.run.archived_workspace_id ||
        !candidate.proposal_sha256 ||
        candidate.decision ||
        !sameDelivery(selected, candidate.delivery) ||
        (selected.acceptingReview && !sameDelivery(selected.acceptingReview, candidate.accepting_review)) ||
        candidate.run?.id !== squad?.run_id
      )
        throw exact();
      const { decision } = await api<{ decision: PremiseDecision }>(scope.session, ROOT + "/scope-premise-decision", {
        data: { run_id: candidate.run.id, proposal_sha256: candidate.proposal_sha256, decision: choice, reason },
      });
      if (
        !validPremiseDecision(decision) ||
        decision.decision !== choice ||
        decision.reason !== reason ||
        decision.proposal_sha256 !== candidate.proposal_sha256 ||
        replaceEqualDeep(candidate.proposal, decision.basis) !== candidate.proposal
      )
        throw exact();
      return decision;
    },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: receiptKey });
    },
  });
  return { preview, mutation };
}

export function useEvidencePlacementPreview(scope: ResultsScope, selected: EvidenceReceipt, offer?: Offer) {
  return useQuery({
    queryKey: [...queryScope(scope), "evidence-preview", evidenceKey(selected), offer?.id],
    queryFn: async ({ signal }) => {
      if (!offer) throw exact();
      const preview = await api<EvidencePreview>(
        scope.session,
        ROOT + "/placement-preview" + params({ offer: offer.id, evidence: selected.evidence_id }),
        { signal },
      );
      const { proposal } = preview;
      if (
        preview.offer.id !== offer.id ||
        preview.evidence_id !== selected.evidence_id ||
        (preview.receipt && !sameEvidence(selected, preview.receipt)) ||
        (proposal &&
          (preview.placement.status !== "candidate" ||
            !preview.receipt ||
            proposal.offer_id !== offer.id ||
            proposal.evidence_id !== selected.evidence_id ||
            proposal.claim_id !== selected.claim_id ||
            proposal.contract_sha256 !== selected.contract_sha256 ||
            proposal.node_id !== preview.receipt.placement.node_id))
      )
        throw exact();
      return preview;
    },
    enabled: false,
    retry: false,
    gcTime: 0,
  });
}
