import { useQuery } from "@tanstack/react-query";
import { ApiError, api } from "./client";
import { useFallbackInterval } from "./liveUpdates";
import type { Squad, SquadRole, SquadTemplate } from "./teamSquads";

export type InputPin = { source_id: string; reference_id: string; sha256: string };
export type ResearchDirection = {
  title: string;
  question: string;
  deliverable: string;
  acceptance_criteria: string;
  required_capabilities: string[];
  claim_id: string | null;
  proof_note: { claim_id: string; node_id: string; draft_revision: string } | null;
};
export type ResearchOffer = {
  id: string;
  direction: ResearchDirection;
  inputs: InputPin[];
  input_status: "ready" | "needs_recheck" | "source_unavailable";
  created_at: string;
};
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
type Plan = {
  output?: "patch";
  source_directory?: SourceDirectory;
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
type RunOutput = { output?: undefined; source_mode?: never } | { output: "patch"; source_mode?: SourceMode };
export type SquadRunRequest = { run_id: string; squad_id: string; offer_id: string } & RunOutput;
export type SquadRunApproval = SquadRunRequest & { token: string; confirm_external: boolean };
export type SquadRunPreview = SquadRunRequest & {
  plan: Plan;
  scopes: Record<SquadRole, RunScope>;
  token: string;
  external: boolean;
  outgoing: {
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

export function reviewedPatchTask(run: SquadRun): string | undefined {
  if (run.plan.output !== "patch" || run.state !== "completed" || run.stage !== "report" || run.outcome !== "passed")
    return;
  const delivery = run.steps.at(-2);
  const review = run.steps.at(-1);
  if (
    delivery?.result_sha256 &&
    (delivery.stage === "execute" || delivery.stage === "rework") &&
    review?.verdict === "accept" &&
    review.predecessor_id === delivery.task_id &&
    review.predecessor_sha256 === delivery.result_sha256
  )
    return delivery.task_id;
}

export function useResearchOffers(session: string, workspace?: string) {
  return useQuery({
    queryKey: [...researchIssuesKey(session), workspace],
    enabled: Boolean(workspace),
    queryFn: ({ signal }) =>
      api<{ items: ResearchOffer[]; next_cursor: null }>(
        session,
        `/api/v1/workspaces/${encodeURIComponent(workspace ?? "")}/research-issues`,
        { signal },
      ),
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

export async function previewSquadRun(session: string, data: SquadRunRequest) {
  const preview = await api<SquadRunPreview>(session, ROOT + "/preview", { data });
  if (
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
