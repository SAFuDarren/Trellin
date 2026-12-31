// SPDX-License-Identifier: Apache-2.0
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type CoordinatorAppliedPreference = {
  id: string;
  title: string;
  scope: string;
  kind: string;
};

export type CoordinatorClarification = {
  id: string;
  question: string;
  resolved: boolean;
  answer: string;
};

export type CoordinatorStepStatus =
  | "needs_approval"
  | "waiting_dependency"
  | "ready"
  | "running"
  | "completed"
  | "failed"
  | "cancelled";

export type CoordinatorStep = {
  id: string;
  order: number;
  title: string;
  role_hint: string;
  assigned_agent_id: string | null;
  assigned_agent_name: string;
  depends_on: string[];
  status: CoordinatorStepStatus;
  waiting_reason: string;
  requires_approval: boolean;
  approved: boolean;
  result_summary: string;
  result_href: string;
  error_message: string;
  attempt_count: number;
  updated_at: string;
};

export type CoordinatorReport = {
  id: string;
  kind: string;
  message: string;
  href: string;
  created_at: string;
};

export type CoordinatorPlan = {
  id: string;
  revision: number;
  workspace_id: string;
  thread_id: string | null;
  origin_href: string;
  claim_id: string | null;
  claim_title: string;
  directive: string;
  status: string;
  next_action: string;
  applied_preferences: CoordinatorAppliedPreference[];
  clarifications: CoordinatorClarification[];
  steps: CoordinatorStep[];
  reports: CoordinatorReport[];
  linked_notification_ids: string[];
  created_at: string;
  updated_at: string;
};

const ROOT = "/api/coordinator/plans";

export function useCoordinatorPlans(session: string, threadId?: string) {
  return useQuery({
    queryKey: ["coordinator-plans", session, threadId ?? "all"],
    retry: false,
    queryFn: ({ signal }) => {
      const path = threadId ? `${ROOT}?thread_id=${encodeURIComponent(threadId)}` : ROOT;
      return api<{ workspace_id: string; plans: CoordinatorPlan[] }>(session, path, { signal });
    },
  });
}

export function useCoordinatorActions(session: string) {
  const client = useQueryClient();
  const invalidate = () => client.invalidateQueries({ queryKey: ["coordinator-plans", session] });

  const createPlan = useMutation({
    mutationFn: (payload: { directive: string; thread_id?: string; claim_id?: string; claim_title?: string }) =>
      api<{ plan: CoordinatorPlan }>(session, `${ROOT}/create`, { data: payload }),
    onSuccess: invalidate,
  });

  const approvePlan = useMutation({
    mutationFn: (payload: {
      plan_id: string;
      revision?: number;
      step_id?: string;
      clarification_answers?: Record<string, string>;
    }) => api<{ plan: CoordinatorPlan }>(session, `${ROOT}/approve`, { data: payload }),
    onSuccess: invalidate,
  });

  const updateStep = useMutation({
    mutationFn: (payload: {
      plan_id: string;
      step_id: string;
      action: "complete" | "fail" | "retry" | "cancel" | "approve";
      revision?: number;
      result_summary?: string;
      result_href?: string;
      error_message?: string;
    }) => api<{ plan: CoordinatorPlan }>(session, `${ROOT}/step`, { data: payload }),
    onSuccess: invalidate,
  });

  return { createPlan, approvePlan, updateStep };
}
