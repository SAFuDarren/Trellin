// #282: single display description for proof jobs and Agent tasks across Team -> Jobs, Agent tasks, and Activity.
import type { TFunction } from "i18next";
import { agentWorkDisplayStatus, type AgentWorkStatus, type AgentWorkSummary } from "../api/agentWork";
import type { Job } from "../api/sections";
import type { TeamAgent } from "../api/teamAgents";
import { activityStateText, harnessName, prettyModel } from "../workbench/text";

export function measurement(value: string | number | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

export function formatDurationMs(t: TFunction, ms: string | number | null | undefined): string {
  const value = measurement(ms);
  if (value === null) return t("team.unknown");
  const seconds = Math.max(0, Math.round(value / 1000));
  return seconds < 60
    ? t("team.seconds", { count: seconds })
    : t("team.minutes", { minutes: Math.floor(seconds / 60), seconds: seconds % 60 });
}

export function providerModelLabel(t: TFunction, provider?: string | null, model?: string | null): string {
  return [
    provider && t(`team.providers.${provider}`, { defaultValue: harnessName(provider) || provider }),
    model && prettyModel(model),
  ]
    .filter(Boolean)
    .join(" · ");
}

export function jobElapsedMs(job: Job, now = Date.now()): number | null {
  const recorded = measurement(job.execution_ms);
  if (recorded !== null) return recorded;
  if (job.state === "running" && job.running_since) {
    const started = Date.parse(job.running_since);
    if (Number.isFinite(started)) return Math.max(0, now - started);
  }
  return null;
}

export type JobDescription = {
  kindLabel: string;
  targetLabel: string;
  /** What the job is working on (kind plus obligation or target), never just the model name. */
  what: string;
  /** Who runs the job (provider/model or Lean verifier), empty if unrecorded. */
  actor: string;
  /** Display-safe actor string (falls back to "Not recorded"). */
  actorDisplay: string;
  state: string;
  stateLabel: string;
  startedAt: string | null;
  durationMs: number | null;
  durationLabel: string;
};

export function describeJob(t: TFunction, job: Job, options?: { now?: number }): JobDescription {
  const kindLabel =
    job.kind === "verify"
      ? t("activityKind.lean")
      : job.kind === "prove"
        ? t("workspaceActivity.proofJob")
        : t("activityKind.task");
  const obligationIndex = job.node_id?.match(/^obligation:[^:]+:(\d+)$/)?.[1];
  const targetLabel = obligationIndex
    ? t("workspaceActivity.obligation", { index: obligationIndex })
    : job.target
      ? t(`team.targets.${job.target}`, { defaultValue: "" })
      : "";
  const what = [kindLabel, targetLabel].filter(Boolean).join(" · ");
  const actor = providerModelLabel(t, job.provider, job.model) || (job.kind === "verify" ? t("team.verifier") : "");
  const durationMs = jobElapsedMs(job, options?.now);
  return {
    kindLabel,
    targetLabel,
    what,
    actor,
    actorDisplay: actor || t("team.unknown"),
    state: job.state,
    stateLabel: activityStateText(t, job.state),
    startedAt: job.running_since || job.submitted_at || job.enqueued_at || null,
    durationMs,
    durationLabel: formatDurationMs(t, durationMs),
  };
}

export type AgentTaskDescription = {
  what: string;
  kindLabel: string;
  actor: string;
  displayStatus: AgentWorkStatus | "deliveryRecorded";
  stateLabel: string;
  updatedAt: string;
  durationMs: number | null;
  durationLabel: string;
};

export function describeAgentTask(
  t: TFunction,
  task: AgentWorkSummary,
  options?: { agents?: ReadonlyMap<string, TeamAgent>; now?: number },
): AgentTaskDescription {
  const displayStatus = agentWorkDisplayStatus(task);
  const created = Date.parse(task.created_at);
  const updated = Date.parse(task.updated_at);
  let durationMs: number | null = null;
  if (task.status === "running" && Number.isFinite(created)) {
    durationMs = Math.max(0, (options?.now ?? Date.now()) - created);
  } else if (Number.isFinite(created) && Number.isFinite(updated) && updated >= created) {
    durationMs = updated - created;
  }
  return {
    what: task.title,
    kindLabel: t(`agentWork.mode.${task.mode}`, { defaultValue: t("activityKind.task") }),
    actor: options?.agents?.get(task.agent_id ?? "")?.name || task.agent_name,
    displayStatus,
    stateLabel: t(`agentWork.status.${displayStatus}`, { defaultValue: activityStateText(t, displayStatus) }),
    updatedAt: task.updated_at,
    durationMs,
    durationLabel: formatDurationMs(t, durationMs),
  };
}
