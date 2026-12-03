import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ApiError, api } from "./client";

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
  mode: string;
  status: string;
  delivered_at: string | null;
  review: { id: string; delivery_sha256: string; decision: string; reviewed_at: string } | null;
  placement: Placement;
  predecessor: DeliveryReceipt | null;
  squad?: { run_id: string; offer_id: string; stage: string; verdict: string | null; outcome: string | null };
  placement_decision?: { run_id: string; action_id: string; decision: string; target: Target };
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

type DeliveryPreview = {
  available: boolean;
  run: { id: string; offer_id: string } | null;
  delivery: DeliveryReceipt | null;
  accepting_review: DeliveryReceipt | null;
  placement: Placement;
  proposal: {
    target: Target;
    delivery: DeliveryReceipt;
    basis: { offer_id: string; run_id: string; proof_note: ProofNote | null };
  } | null;
  formal_verification: string;
  adoption: string;
};

const ROOT = "/api/work-results";
const PAGE_SIZE = 25;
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

function usePages<T>(scope: ResultsScope, path = "") {
  return useInfiniteQuery({
    queryKey: [...queryScope(scope), path, "pages"],
    initialPageParam: null as string | null,
    queryFn: ({ pageParam, signal }) =>
      api<Page<T>>(
        scope.session,
        ROOT + path + params({ limit: String(PAGE_SIZE), ...(pageParam ? { cursor: pageParam } : {}) }),
        { signal },
      ),
    getNextPageParam: (last) => (last.page.has_more ? (last.page.next_cursor ?? undefined) : undefined),
    retry: false,
  });
}

export const useDeliveries = (scope: ResultsScope) => usePages<DeliveryResult>(scope);
export const useEvidenceResults = (scope: ResultsScope) => usePages<EvidenceReceipt>(scope, "/evidence");

export function useDeliveryResult(scope: ResultsScope, selected: DeliveryResult) {
  const run = selected.squad?.run_id ?? selected.placement_decision?.run_id;
  return useQuery({
    queryKey: [...queryScope(scope), "delivery-detail", deliveryKey(selected), run],
    queryFn: async ({ signal }) => {
      const current = await api<{ available: boolean; item: DeliveryResult | null }>(
        scope.session,
        ROOT + "/detail" + params({ task: selected.task_id }),
        { signal },
      ).catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      });
      if (current && !current.available) return null;
      if (current?.item && sameDelivery(selected, current.item)) return { item: current.item, taskAvailable: true };
      // The task endpoint reads the current generation. The recorded run can still carry the selected receipt.
      if (run) {
        const recorded = await api<{ run: { id: string } | null; items: DeliveryResult[] }>(
          scope.session,
          ROOT + "/squad-run" + params({ run }),
          { signal },
        );
        const item =
          recorded.run?.id === run
            ? recorded.items.find((item) => sameDelivery(selected, item) && item.status !== "unavailable")
            : undefined;
        if (item) return { item, taskAvailable: false };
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
    queryKey: [...queryScope(scope), "delivery-preview", deliveryKey(selected), run],
    queryFn: async ({ signal }) => {
      if (!run) throw exact();
      const preview = await api<DeliveryPreview>(
        scope.session,
        ROOT + "/delivery-placement-preview" + params({ run }),
        { signal },
      );
      if (!preview.available) return preview;
      const { delivery, proposal } = preview;
      if (
        preview.run?.id !== run ||
        (offer && preview.run.offer_id !== offer) ||
        (delivery && !sameDelivery(selected, delivery)) ||
        (proposal &&
          (preview.placement.status !== "candidate" ||
            !preview.accepting_review ||
            !sameDelivery(selected, delivery) ||
            !sameDelivery(selected, proposal.delivery) ||
            proposal.basis.run_id !== run ||
            proposal.basis.offer_id !== preview.run.offer_id))
      )
        throw exact();
      return preview;
    },
    enabled: false,
    retry: false,
    gcTime: 0,
  });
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
