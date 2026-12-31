// SPDX-License-Identifier: Apache-2.0
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type ResearchMethodTechnique =
  | "counterexample_search"
  | "assumption_testing"
  | "matched_comparison"
  | "level_separation"
  | "boundary_analysis"
  | "problem_decomposition";

export type ResearchMethodSource = "conversation" | "note" | "decision" | "artifact";
export type ResearchMethodPeriod = "7d" | "30d" | "90d" | "all";
export type ResearchMethodEngagement = "applied" | "evaluated" | "suggested_only" | "ambiguous";
export type ResearchMethodStatus = "observed_strength" | "emerging" | "suggested_only" | "insufficient_evidence";

export const RESEARCH_METHOD_TECHNIQUES: readonly ResearchMethodTechnique[] = [
  "counterexample_search",
  "assumption_testing",
  "matched_comparison",
  "level_separation",
  "boundary_analysis",
  "problem_decomposition",
];

export const RESEARCH_METHOD_SOURCES: readonly ResearchMethodSource[] = [
  "conversation",
  "note",
  "decision",
  "artifact",
];

export const RESEARCH_METHOD_PERIODS: readonly ResearchMethodPeriod[] = ["7d", "30d", "90d", "all"];

export const RESEARCH_METHOD_ENGAGEMENTS: readonly ResearchMethodEngagement[] = [
  "applied",
  "evaluated",
  "suggested_only",
  "ambiguous",
];

export type ResearchMethodExample = {
  id: string;
  revision: number;
  technique: ResearchMethodTechnique;
  engagement: ResearchMethodEngagement;
  occurred_at: string;
  context_id: string;
  context_label: string;
  claim_id: string | null;
  source_kind: ResearchMethodSource;
  source_id: string;
  source_href: string;
  source_excerpt: string;
  summary: string;
  researcher_contribution: string;
  ai_contribution: string;
  outcome: string;
  outcome_supported: boolean;
  researcher_note: string;
  corrected: boolean;
  removed: boolean;
};

export type ResearchMethodSummary = {
  technique: ResearchMethodTechnique;
  status: ResearchMethodStatus;
  total_examples: number;
  applied_count: number;
  evaluated_count: number;
  suggested_only_count: number;
  ambiguous_count: number;
  distinct_contexts: number;
  recent_uses: number;
  last_used_at: string;
  example_ids: string[];
};

export type ResearchMethodStrength = {
  technique: ResearchMethodTechnique;
  applied_or_evaluated_count: number;
  distinct_contexts: number;
  recent_uses: number;
  example_ids: string[];
};

export type ResearchMethodEvidenceLimit = {
  code:
    | "narrow_sources"
    | "no_records"
    | "ai_only_suggestions"
    | "ambiguous_examples"
    | "insufficient_repeated_evidence"
    | "privacy_boundary";
  excluded_sources: ResearchMethodSource[];
  count: number;
};

export type ResearchMethodPracticeOpportunity = {
  technique: ResearchMethodTechnique;
  basis: "ai_suggested_untested" | "underused_on_active_claim";
  target_label: string;
  target_href: string;
  supporting_example_ids: string[];
};

export type ResearchMethodsReview = {
  workspace_id: string;
  period: ResearchMethodPeriod;
  included_sources: ResearchMethodSource[];
  scanned_counts: Record<ResearchMethodSource, number>;
  removed_count: number;
  summaries: ResearchMethodSummary[];
  strengths: ResearchMethodStrength[];
  examples: ResearchMethodExample[];
  evidence_limits: ResearchMethodEvidenceLimit[];
  practice_opportunities: ResearchMethodPracticeOpportunity[];
  privacy_notice: string;
};

export type SaveScopePayload = {
  period: ResearchMethodPeriod;
  included_sources: ResearchMethodSource[];
};

export type SaveOverridePayload = {
  example_id: string;
  revision?: number;
  technique?: ResearchMethodTechnique;
  engagement?: ResearchMethodEngagement;
  summary?: string;
  researcher_contribution?: string;
  ai_contribution?: string;
  outcome?: string;
  outcome_supported?: boolean;
  researcher_note?: string;
};

export type SetRemovedPayload = {
  example_id: string;
  removed: boolean;
  revision?: number;
};

const ROOT = "/api/research-methods";

export const researchMethodsKey = (session: string, workspace: string, includeRemoved: boolean) => [
  "research-methods",
  session,
  workspace,
  includeRemoved ? "with-removed" : "active",
];

export function useResearchMethodsReview(session: string, workspace: string, includeRemoved: boolean, enabled = true) {
  return useQuery({
    queryKey: researchMethodsKey(session, workspace, includeRemoved),
    enabled,
    retry: false,
    queryFn: ({ signal }) => {
      const path = includeRemoved ? `${ROOT}?include_removed=1` : ROOT;
      return api<ResearchMethodsReview>(session, path, { signal });
    },
  });
}

export function useResearchMethodActions(session: string, workspace: string) {
  const client = useQueryClient();
  const invalidate = () => client.invalidateQueries({ queryKey: ["research-methods", session, workspace] });

  const saveScope = useMutation({
    mutationFn: (payload: SaveScopePayload) => api(session, `${ROOT}/scope`, { data: payload }),
    onSuccess: invalidate,
  });

  const saveOverride = useMutation({
    mutationFn: (payload: SaveOverridePayload) => api(session, `${ROOT}/override`, { data: payload }),
    onSuccess: invalidate,
  });

  const setRemoved = useMutation({
    mutationFn: (payload: SetRemovedPayload) => api(session, `${ROOT}/remove`, { data: payload }),
    onSuccess: invalidate,
  });

  return { saveScope, saveOverride, setRemoved };
}
