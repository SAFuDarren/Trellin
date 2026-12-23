// SPDX-License-Identifier: Apache-2.0
import type { TFunction } from "i18next";
import { canManageAgentWork, type AgentWorkSummary } from "../../api/agentWork";
import { ApiError } from "../../api/client";
import { destinationHref } from "../../shell/spaces";
import type { AgentTaskDescription } from "../../shell/workDescriptions";
import { StatusMark } from "../../ui/StatusMark";

export const SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
export const agentWorkHref = (path = "") => destinationHref("agent-work", path);
export const agentTaskHref = (id: string, fromWaiting: boolean) => agentWorkHref(fromWaiting ? `${id}/waiting` : id);
export const eligibleInput = (task: AgentWorkSummary) =>
  canManageAgentWork(task) && task.delivery_sha256 && ["delivered", "accepted"].includes(task.status);
export function workError(t: TFunction, error: unknown, fallback: string) {
  const code = error instanceof ApiError ? (error.code ?? error.message) : typeof error === "string" ? error : "";
  const key = code.startsWith("connection.") ? `errors.${code}` : `agentWork.errors.${code.split(".").at(-1)}`;
  return t(key, { defaultValue: t(`agentWork.errors.${fallback}`) });
}

export function AgentTaskStatus({ info }: { info: AgentTaskDescription }) {
  return (
    <span className="agent-work-state">
      <StatusMark kind="task" value={info.displayStatus} />
      {info.stateLabel}
    </span>
  );
}
