import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { AutomationPauseRequest, AutomationPauseReview } from "./claims.generated";
import { api } from "./client";

/** #94: automation rules created, approved and stopped from the workbench. */
export type AutomationTemplateId = "lean-reuse" | "observe";
export type AutomationAction = AutomationTemplateId | "proof";
export type AutomationDraft = {
  template: AutomationAction | "";
  claim_id: string;
  priority?: number;
  max_rounds?: number;
  proof_timeout_seconds?: number;
  proof_max_attempts?: number;
  budget_seconds?: number;
};
export type AutomationInput = AutomationDraft & {
  template: AutomationAction;
  packet_id: string;
  priority: number;
  lean_statement_id?: string;
};
export type AutomationBasis = {
  packet_id?: string | null;
  packet_sha256?: string | null;
  statement?: string | null;
  contract_sha256?: string | null;
  paused?: boolean;
  pause_revision?: number | null;
};
export type AutomationMissing = "basis" | "questions" | "lean_statement";
export type AutomationTemplates = {
  templates: {
    id: AutomationTemplateId;
    claims: (AutomationBasis & {
      claim_id: string;
      title: string | null;
      missing: AutomationMissing | null;
      local_routes?: boolean;
      lean_statement_id?: string | null;
      proof_available?: boolean;
      metric?: string;
    })[];
  }[];
};
export type AutomationReview = AutomationBasis & {
  policy_id: string;
  claim_id: string;
  claim_title: string | null;
  fingerprint: string;
  state: string | null;
  approved: boolean;
  stopped: boolean;
  template: AutomationAction;
  lean_statement_id?: string | null;
  lean_statement_sha256?: string | null;
  priority?: number;
  proof_timeout_seconds?: number;
  proof_max_attempts?: number;
  on_device?: boolean;
  requires_connection_review?: boolean;
  metric: string | null;
  actions: string[] | null;
  model_rounds: number;
  route_parallelism?: number;
  route_stall_limit?: number;
  budget_seconds: number | null;
  max_rounds: number | null;
};
export type AutomationApproval = AutomationReview & { run: "started" | "waiting" | "failed" | "already" };

export function useAutomationTemplates(session: string, enabled = true) {
  return useQuery({
    queryKey: ["automation-templates", session],
    queryFn: ({ signal }) => api<AutomationTemplates>(session, "/api/automation", { signal }),
    enabled,
    retry: false,
  });
}

function useAutomationWrite<Input, Output>(session: string, path: string) {
  const queries = useQueryClient();
  return useMutation({
    mutationFn: (data: Input) => api<Output>(session, path, { data }),
    onSettled: () => {
      void queries.invalidateQueries({ queryKey: ["progress"] });
      void queries.invalidateQueries({ queryKey: ["automation-templates", session] });
    },
  });
}

export function useProposeAutomation(session: string) {
  return useAutomationWrite<AutomationInput, AutomationReview>(session, "/api/automation/propose");
}

export function usePauseAutomation(session: string) {
  return useAutomationWrite<AutomationPauseRequest, AutomationPauseReview>(session, "/api/automation/pause");
}

export function useApproveAutomation(session: string) {
  return useAutomationWrite<{ policy_id: string; fingerprint: string; reason: string }, AutomationApproval>(
    session,
    "/api/automation/approve",
  );
}

export function useStopAutomation(session: string) {
  return useAutomationWrite<{ policy_id: string; reason: string }, AutomationReview>(session, "/api/automation/stop");
}
