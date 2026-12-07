import { useQuery } from "@tanstack/react-query";
import { ApiError, api, apiBlob } from "./client";
import { workspaceId as isUuid } from "./workspaceEvents";
import { useFallbackInterval } from "./liveUpdates";
import type { AdvancementPolicy, PromotionPolicy, Squad, SquadRole, SquadTemplate } from "./teamSquads";
import type { InputPin, ResearchDirection, ResearchOffer, ResearchOfferDetail } from "./claims.generated";

export type { InputPin, ResearchDirection, ResearchOffer } from "./claims.generated";

type SourceSnapshot = { format_version: number; sha256: string; file_count: number; byte_count: number };
export type SourceMode = "direct" | "isolated";
export type SourceDirectory = {
  version: 1;
  mode: SourceMode;
  kind: "folder" | "copy" | "worktree";
  source_revision: string;
  base?: string;
  repository?: string;
};
type GoalStatement = { wording: string; lean: string };
export type PremiseGoal = GoalStatement & { claim_id: string; frame_sha256: string };
type PlanWorkflow = {
  proposer?: {
    agent_id: string;
    name: string;
    revision: number;
    connection_id: string;
    connection_fingerprint: string;
  };
  methodology_preset?: { id: string; name: string; builtin: boolean; revision: number };
  role_guidance_sha256?: string;
  advancement_policy?: AdvancementPolicy;
  promotion_policy?: PromotionPolicy;
};
type Plan = {
  output?: "patch" | "scope_premise_v1";
  goal_statement?: GoalStatement;
  scope_target?: { claim_id: string; frame_sha256: string; goal_id: string; contract_sha256: string };
  source_directory?: SourceDirectory;
  workflow?: PlanWorkflow;
  id: string;
  workspace_id: string;
  squad: Squad;
  template: SquadTemplate;
  offer: { id: string; fingerprint: string; inputs: InputPin[] };
  source_snapshot?: SourceSnapshot;
};
type RunScope = {
  agent_id: string;
  agent_name: string;
  agent_revision: number;
  title: string;
  external: boolean;
  tools: string[];
  connection: { id: string; provider: string; model: string; fingerprint: string };
  limits: { wall_seconds: number; max_output_tokens: number; output_token_limit_enforced: boolean };
};
type RunOutput = { output?: "scope_premise_v1"; source_mode?: never } | { output: "patch"; source_mode?: SourceMode };
export type SquadRunRequest = { run_id: string; squad_id: string; offer_id: string } & RunOutput;
export type SquadRunApproval = SquadRunRequest & { token: string; confirm_external: boolean };
export type SquadRunPreview = SquadRunRequest & {
  plan: Plan;
  scopes: Record<SquadRole, RunScope>;
  token: string;
  external: boolean;
  outgoing: {
    goal_statement?: GoalStatement;
    direction: ResearchDirection;
    input_pins: InputPin[];
    role_instructions: Record<SquadRole, string>;
    prior_run_deliveries: boolean;
    source_snapshot?: SourceSnapshot;
  };
  max_calls: number;
  max_rework: number;
};
export const RUN_STAGES = ["execute", "review", "rework", "review-rework", "report"] as const;
export const RUN_STATES = ["ready", "running", "completed", "blocked"] as const;
type SquadStage = (typeof RUN_STAGES)[number];
export type SquadStep = {
  stage: Exclude<SquadStage, "report">;
  task_id: string;
  call_id: string;
  generation: number;
  predecessor_id: string | null;
  predecessor_sha256: string | null;
  result_sha256: string | null;
  verdict: "accept" | "return" | null;
  error: string | null;
};
type RunReceipt = {
  stage: SquadStep["stage"];
  task_id: string;
  generation: number;
  receipt_sha256: string;
  agent_id: string;
  decision: SquadStep["verdict"];
};
export type SquadRun = {
  id: string;
  offer_id: string;
  workspace_id: string;
  archived_workspace_id?: string;
  plan: Plan;
  scopes: Record<SquadRole, RunScope>;
  stage: SquadStage;
  state: (typeof RUN_STATES)[number];
  outcome: string | null;
  steps: SquadStep[];
  created_at: string;
  updated_at: string;
  progress: { archived: boolean; blocker: string | null; responsible_agent_id: string | null };
  report: { id: string; offer_id: string; outcome: string; receipts: RunReceipt[] } | null;
  reconciliation: { call_id: string; reason: string; recorded_at: string } | null;
};
type SourceFiles = {
  source_snapshot: SourceSnapshot;
  source_files: (Pick<InputPin, "reference_id" | "sha256"> & { path?: string; text: string })[];
};

const ROOT = "/api/squad-runs";
export const researchIssuesKey = (session: string) => ["research-issues", session];
export const squadRunsKey = (session: string) => ["squad-runs", session];
export const offerRunsKey = (session: string, offer: string) => [...squadRunsKey(session), "offer", offer];
export const squadRunKey = (session: string, id: string) => [...squadRunsKey(session), "run", id];
export const runActive = (run: Pick<SquadRun, "state" | "progress">) =>
  !run.progress.archived && (run.state === "ready" || run.state === "running");

function acceptedSteps(run: SquadRun) {
  if (run.state !== "completed" || run.stage !== "report" || run.outcome !== "passed") return;
  const delivery = run.steps.at(-2);
  const review = run.steps.at(-1);
  if (
    delivery?.result_sha256 &&
    review?.result_sha256 &&
    ((run.steps.length === 2 && delivery.stage === "execute" && review.stage === "review") ||
      (run.steps.length === 4 && delivery.stage === "rework" && review.stage === "review-rework")) &&
    review.verdict === "accept" &&
    review.predecessor_id === delivery.task_id &&
    review.predecessor_sha256 === delivery.result_sha256
  )
    return { delivery, review };
}

export function reviewedPatchTask(run: SquadRun): string | undefined {
  return run.plan.output === "patch" ? acceptedSteps(run)?.delivery.task_id : undefined;
}

export function reviewedPremiseSelection(run: SquadRun) {
  if (
    run.plan.output !== "scope_premise_v1" ||
    run.progress.archived ||
    run.archived_workspace_id ||
    run.report?.id !== run.id ||
    run.report.offer_id !== run.offer_id ||
    run.report.outcome !== "passed" ||
    run.plan.workspace_id !== run.workspace_id ||
    run.plan.offer.id !== run.offer_id
  )
    return;
  const target = run.plan.scope_target;
  if (
    !target ||
    !isUuid(target.goal_id) ||
    !isUuid(target.claim_id) ||
    !/^[a-f0-9]{64}$/.test(target.frame_sha256) ||
    !/^[a-f0-9]{64}$/.test(target.contract_sha256)
  )
    return;
  const steps = acceptedSteps(run);
  if (!steps) return;
  const { delivery, review } = steps;
  const receipts = run.report.receipts;
  if (receipts.length !== run.steps.length) return;
  function matches(step: SquadStep, recorded: RunReceipt | undefined, role: SquadRole) {
    return (
      recorded &&
      recorded.task_id === step.task_id &&
      recorded.generation === step.generation &&
      recorded.stage === step.stage &&
      recorded.decision === step.verdict &&
      recorded.receipt_sha256 === step.result_sha256 &&
      recorded.agent_id === run.scopes[role].agent_id
    );
  }
  if (!matches(delivery, receipts.at(-2), "executor") || !matches(review, receipts.at(-1), "reviewer")) return;
  const identity = (step: SquadStep) => ({
    task_id: step.task_id,
    generation: step.generation,
    delivery_sha256: step.result_sha256!,
  });
  return {
    ...identity(delivery),
    acceptingReview: identity(review),
    approvedTarget: target,
    squad: {
      run_id: run.id,
      offer_id: run.offer_id,
      stage: delivery.stage,
      outcome: run.outcome,
      verdict: delivery.verdict,
    },
  };
}

export function researchIssuesPath(workspace: string) {
  return `/api/v1/workspaces/${encodeURIComponent(workspace)}/research-issues`;
}

export async function readResearchOffer(session: string, workspace: string, id: string, signal?: AbortSignal) {
  const { issue } = await api<ResearchOfferDetail>(
    session,
    `${researchIssuesPath(workspace)}/${encodeURIComponent(id)}`,
    { signal },
  );
  if (issue?.id !== id) throw new ApiError(409, "squadRun.mismatched_record");
  return issue;
}

export function useResearchOffer(session: string, workspace?: string, id?: string) {
  return useQuery({
    queryKey: [...researchIssuesKey(session), workspace, "offer", id],
    enabled: Boolean(workspace && id),
    queryFn: ({ signal }) => readResearchOffer(session, workspace ?? "", id ?? "", signal),
    refetchInterval: useFallbackInterval(8000),
    retry: false,
  });
}

export function useResearchOffers(session: string, workspace?: string) {
  return useQuery({
    queryKey: [...researchIssuesKey(session), workspace],
    enabled: Boolean(workspace),
    queryFn: ({ signal }) =>
      api<{ items: ResearchOffer[]; next_cursor: null }>(session, researchIssuesPath(workspace ?? ""), { signal }),
    refetchInterval: useFallbackInterval(8000),
    retry: false,
  });
}

export function useResearchBoardRuns(session: string, enabled: boolean) {
  return useQuery({
    queryKey: [...squadRunsKey(session), "research-board"],
    enabled,
    queryFn: ({ signal }) => api<{ available: boolean; runs: SquadRun[] }>(session, ROOT, { signal }),
    refetchInterval: useFallbackInterval(8000),
    retry: false,
  });
}

export function useOfferRuns(session: string, offer: string) {
  return useQuery({
    queryKey: offerRunsKey(session, offer),
    queryFn: ({ signal }) =>
      api<{ available: boolean; runs: SquadRun[] }>(session, `${ROOT}?offer=${offer}`, { signal }),
    refetchInterval: useFallbackInterval(8000),
    retry: false,
  });
}

export async function readSquadRun(session: string, id: string, signal?: AbortSignal) {
  const { run } = await api<{ run: SquadRun }>(session, `${ROOT}?run=${encodeURIComponent(id)}`, { signal });
  if (run.id !== id) throw new ApiError(409, "squadRun.mismatched_record");
  return run;
}

export function useSquadRun(session: string, id: string) {
  const fallback = useFallbackInterval(8000);
  return useQuery({
    queryKey: squadRunKey(session, id),
    queryFn: ({ signal }) => readSquadRun(session, id, signal),
    refetchInterval: ({ state }) =>
      fallback && state.data && !state.data.progress.archived ? (runActive(state.data) ? 2500 : fallback) : false,
    retry: false,
  });
}

function exactGoalStatement(statement: GoalStatement | undefined, goal: PremiseGoal) {
  return (
    statement &&
    Object.keys(statement).length === 2 &&
    statement.wording === goal.wording &&
    statement.lean === goal.lean
  );
}

export async function previewSquadRun(
  session: string,
  data: SquadRunRequest,
  workspace?: string,
  revision?: string,
  goal?: PremiseGoal,
) {
  const preview = await api<SquadRunPreview>(session, ROOT + "/preview", { data });
  if (
    (workspace !== undefined && preview.plan.workspace_id !== workspace) ||
    (revision !== undefined && preview.plan.source_directory?.source_revision !== revision) ||
    (data.output === "scope_premise_v1" &&
      (!goal ||
        !exactGoalStatement(preview.plan.goal_statement, goal) ||
        !exactGoalStatement(preview.outgoing.goal_statement, goal) ||
        preview.plan.scope_target?.claim_id !== goal.claim_id ||
        preview.plan.scope_target.frame_sha256 !== goal.frame_sha256 ||
        !isUuid(preview.plan.scope_target.goal_id) ||
        !/^[a-f0-9]{64}$/.test(preview.plan.scope_target.contract_sha256))) ||
    preview.output !== data.output ||
    preview.source_mode !== data.source_mode ||
    preview.plan.output !== data.output ||
    preview.plan.source_directory?.mode !== data.source_mode ||
    preview.run_id !== data.run_id ||
    preview.squad_id !== data.squad_id ||
    preview.offer_id !== data.offer_id ||
    preview.plan.squad.id !== data.squad_id ||
    preview.plan.offer.id !== data.offer_id
  ) {
    throw new ApiError(409, "squadRun.mismatched_record");
  }
  return preview;
}

export async function approveSquadRun(session: string, data: SquadRunApproval, expectedPlan?: string) {
  // An unreadable response can follow a successful commit. Resolve that exact ID
  // before offering a retry, and keep the same request ID if it is still unknown.
  let run: SquadRun;
  try {
    ({ run } = await api<{ run: SquadRun }>(session, ROOT + "/approve", { data }));
  } catch (error) {
    if (error instanceof ApiError) {
      const code = error.code ?? error.message;
      // These application errors establish that the approval did not commit.
      if (
        (error.status < 500 && code !== "unreadable_response") ||
        [
          "agentWork.runtimeUnavailable",
          "agentWork.deliveryUnavailable",
          "research_issue.storage_unavailable",
          "research_issue.source_unavailable",
          "team_squads.unavailable",
        ].includes(code)
      ) {
        throw error;
      }
    }
    try {
      run = await readSquadRun(session, data.run_id);
    } catch {
      throw new ApiError(503, "squadRun.approval_unknown");
    }
  }
  if (
    (expectedPlan !== undefined && run.plan.id !== expectedPlan) ||
    run.plan.output !== data.output ||
    run.plan.source_directory?.mode !== data.source_mode ||
    run.id !== data.run_id ||
    run.offer_id !== data.offer_id ||
    run.plan.squad.id !== data.squad_id ||
    run.plan.offer.id !== data.offer_id ||
    run.progress.archived ||
    Object.values(run.scopes).some((scope) => scope.external) !== data.confirm_external
  ) {
    throw new ApiError(409, "squadRun.mismatched_record");
  }
  return run;
}

export type SourceModePreference = { source_revision: string; source_mode: SourceMode | null };
export const sourceModeKey = (session: string, workspace: string) => ["squad-source-mode", session, workspace];

function validPreference(value: SourceModePreference | null): value is SourceModePreference {
  return (
    !!value &&
    typeof value.source_revision === "string" &&
    /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(value.source_revision) &&
    (value.source_mode === null || value.source_mode === "direct" || value.source_mode === "isolated")
  );
}

export function useProjectSourceMode(session: string, workspace: string, enabled: boolean) {
  return useQuery({
    queryKey: sourceModeKey(session, workspace),
    enabled: enabled && !!workspace,
    retry: false,
    queryFn: async ({ signal }) => {
      let value: SourceModePreference;
      try {
        value = await api<SourceModePreference>(session, ROOT + "/source-mode", { signal });
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
      if (!validPreference(value)) throw new ApiError(409, "squadRun.mismatched_record");
      return value;
    },
  });
}

export async function saveProjectSourceMode(session: string, preference: SourceModePreference) {
  const saved = await api<SourceModePreference>(session, ROOT + "/source-mode", { data: preference });
  if (
    !validPreference(saved) ||
    saved.source_revision !== preference.source_revision ||
    saved.source_mode !== preference.source_mode
  )
    throw new ApiError(409, "squadRun.mismatched_record");
  return saved;
}

type RetirementState = "ready" | "retiring" | "retired_preserved";
export type RetirementPreview = { run_id: string; state: RetirementState; token: string };

export async function previewRetirement(session: string, run: string) {
  const preview = await api<RetirementPreview>(session, ROOT + "/retire-directory/preview", { data: { run_id: run } });
  if (
    !preview ||
    preview.run_id !== run ||
    !["ready", "retiring", "retired_preserved"].includes(preview.state) ||
    typeof preview.token !== "string" ||
    !preview.token
  )
    throw new ApiError(409, "squadRun.mismatched_record");
  return preview;
}

export async function confirmRetirement(session: string, run: string, preview: RetirementPreview) {
  if (preview.run_id !== run || preview.state === "retired_preserved")
    throw new ApiError(409, "squadRun.mismatched_record");
  const result = await api<{ run_id: string; state: RetirementState }>(session, ROOT + "/retire-directory", {
    data: { run_id: run, token: preview.token, confirm_external: false },
  });
  if (result?.run_id !== run || result.state !== "retired_preserved")
    throw new ApiError(409, "squadRun.mismatched_record");
}

export function useRunSource(session: string, run: string, snapshot: string) {
  return useQuery({
    queryKey: ["squad-run-source", session, run, snapshot],
    queryFn: async ({ signal }) => {
      const source = await api<SourceFiles>(session, `${ROOT}/source-snapshot?run=${encodeURIComponent(run)}`, {
        signal,
      });
      if (source.source_snapshot.sha256 !== snapshot) throw new ApiError(409, "squadRun.mismatched_record");
      return source;
    },
    staleTime: Infinity,
    retry: false,
  });
}

export type SourceWorkspaceSummary = {
  bound: boolean;
  folder_name: string | null;
  is_git: boolean;
  isolated_kind: "worktree" | "copy" | null;
  source_revision: string | null;
  source_mode: SourceMode | null;
  status: string;
};

export type WritebackConsent = {
  format_version: 1;
  consented: boolean;
  enabled: boolean;
  allowed_prefixes: string[];
  updated_at: string | null;
};

export type WritebackConflict = { reason: string; path?: string; reference_id?: string };

export type WritebackReceipt = {
  request_id: string;
  run_id?: string;
  delivery_receipt_sha256: string;
  review_receipt_sha256: string;
  applied_files?: { path: string; reference_id: string; base_sha256: string; new_sha256: string }[];
  applied_at?: string;
};

export type ApplyWritebackResult = {
  run_id: string;
  status: "applied" | "already_applied" | "consent_required" | "conflict";
  receipt: WritebackReceipt | null;
  conflicts: WritebackConflict[];
  fallback: "patch_export" | null;
};

const WRITEBACK_CONSENT_ROOT = "/api/source-writeback/consent";

export const sourceWorkspaceKey = (session: string, workspace: string) => ["source-workspace", session, workspace];
export const writebackConsentKey = (session: string, workspace: string) => ["writeback-consent", session, workspace];

export function useSourceWorkspace(session: string, workspace: string, enabled = true) {
  return useQuery({
    queryKey: sourceWorkspaceKey(session, workspace),
    enabled: enabled && !!session && !!workspace,
    retry: false,
    queryFn: async ({ signal }) => {
      try {
        return await api<SourceWorkspaceSummary>(session, ROOT + "/source-workspace", { signal });
      } catch (error) {
        if (error instanceof ApiError && (error.status === 404 || error.status === 403 || error.status === 409))
          return null;
        throw error;
      }
    },
  });
}

export function useWritebackConsent(session: string, workspace: string, enabled = true) {
  return useQuery({
    queryKey: writebackConsentKey(session, workspace),
    enabled: enabled && !!session && !!workspace,
    retry: false,
    queryFn: async ({ signal }) => {
      try {
        return await api<WritebackConsent>(session, WRITEBACK_CONSENT_ROOT, { signal });
      } catch (error) {
        if (error instanceof ApiError && (error.status === 404 || error.status === 403 || error.status === 409))
          return null;
        throw error;
      }
    },
  });
}

export function updateWritebackConsent(
  session: string,
  update: { consented?: boolean; enabled?: boolean; allowed_prefixes?: string[] },
) {
  return api<WritebackConsent>(session, WRITEBACK_CONSENT_ROOT, { data: update });
}

export async function applyReviewedPatch(session: string, run: string) {
  const result = await api<ApplyWritebackResult>(session, ROOT + "/apply-writeback", { data: { run_id: run } });
  if (!result || result.run_id !== run) throw new ApiError(409, "squadRun.mismatched_record");
  return result;
}

export async function downloadReviewedPatch(session: string, run: string) {
  const blob = await apiBlob(session, `${ROOT}/reviewed-patch/download?run=${encodeURIComponent(run)}`);
  const url = URL.createObjectURL(blob);
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = `reviewed-patch-${run.slice(0, 8)}.patch`;
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    URL.revokeObjectURL(url);
  }
}
