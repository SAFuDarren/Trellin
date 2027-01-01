// SPDX-License-Identifier: Apache-2.0
import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import {
  AGENT_WORK_MODES,
  useAgentWorkActions,
  type AgentWorkMode,
  type AgentWorkPreview,
  type AgentWorkRequest,
  type AgentWorkSummary,
} from "../../api/agentWork";
import { useTeamAgents } from "../../api/teamAgents";
import { destinationHref } from "../../shell/spaces";
import { Button } from "../../ui/Button";
import { Picker } from "../FloatingControls";
import { Empty } from "../SectionLayout";
import { TeamAgentAvatar } from "../TeamAgentAvatar";
import { AgentWorkApproval } from "./AgentWorkApproval";
import { SHA, agentWorkHref, workError } from "./shared";

type Draft = {
  agent_id: string;
  mode: AgentWorkMode;
  title: string;
  instructions: string;
  criteria: string;
  checkout: string;
  revision: string;
  files: string;
  predecessor_id: string;
};

export function NewAgentWork({
  session,
  agentId,
  predecessor,
  candidates,
}: {
  session: string;
  agentId?: string;
  predecessor?: AgentWorkSummary;
  candidates: AgentWorkSummary[];
}) {
  const { t } = useTranslation();
  const actions = useAgentWorkActions(session);
  const agents = useTeamAgents(session);
  const [taskId] = useState(() => crypto.randomUUID());
  const [draft, setDraft] = useState<Draft>({
    agent_id: agentId ?? "",
    mode: predecessor ? "review" : "implement",
    title: predecessor ? t("agentWork.reviewTitle", { title: predecessor.title }) : "",
    instructions: "",
    criteria: "",
    checkout: "",
    revision: "",
    files: "",
    predecessor_id: predecessor?.id ?? "",
  });
  const [prepared, setPrepared] = useState<{ request: AgentWorkRequest; approval: AgentWorkPreview } | null>(null);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const busy = useRef(false);
  const requiresSource = draft.mode === "implement";
  const chosenAgent = agents.data?.agents.find((agent) => agent.id === draft.agent_id);
  const chosenDelivery = candidates.find((candidate) => candidate.id === draft.predecessor_id);
  const selectionIncomplete = !chosenAgent || (draft.mode === "review" && !predecessor && !chosenDelivery);

  function update(values: Partial<Draft>) {
    setDraft((current) => ({ ...current, ...values }));
    setNotice("");
  }

  async function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy.current || selectionIncomplete) return;
    const files = draft.files
      .split("\n")
      .map((path) => path.trim())
      .filter(Boolean);
    const request: AgentWorkRequest = {
      task_id: taskId,
      agent_id: draft.agent_id,
      mode: draft.mode,
      title: draft.title.trim(),
      instructions: draft.instructions.trim(),
      criteria: draft.criteria.trim(),
      ...(requiresSource ? { checkout: draft.checkout.trim(), revision: draft.revision.trim(), files } : {}),
      ...(draft.mode === "review" ? { predecessor_id: draft.predecessor_id } : {}),
    };
    if (
      !request.title ||
      !request.instructions ||
      !request.criteria ||
      (draft.mode === "review" && !request.predecessor_id) ||
      (requiresSource &&
        (!request.checkout || !SHA.test(request.revision ?? "") || files.length === 0 || files.length > 12))
    ) {
      setNotice(t("agentWork.errors.invalid"));
      return;
    }
    busy.current = true;
    setPending(true);
    setNotice("");
    try {
      const approval = await actions.preview(request);
      setPrepared({ request, approval });
    } catch (error) {
      setNotice(workError(t, error, "preview"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  async function start() {
    if (!prepared || busy.current) return;
    busy.current = true;
    setPending(true);
    setNotice("");
    try {
      const task = await actions.start(prepared.request, prepared.approval);
      window.location.hash = agentWorkHref(task.id);
    } catch (error) {
      setNotice(workError(t, error, "start"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  function edit() {
    setPrepared(null);
    setNotice("");
  }

  if (agents.isPending) return <Empty>{t("common.loading")}</Empty>;
  if (agents.isError) {
    return (
      <div className="page-body agent-work-body">
        <p className="project-entry-status" role="alert">
          {t("teamAgents.listFailed")}
        </p>
        <div className="project-entry-buttons">
          <Button unstyled className="button" onClick={() => void agents.refetch()}>
            {t("agentWork.retry")}
          </Button>
        </div>
      </div>
    );
  }
  if (!agents.data.agents.length) {
    return (
      <div className="page-body agent-work-body">
        <p>{t("agentWork.noAgents")}</p>
        <div className="project-entry-buttons">
          <a className="button" href={destinationHref("team", "agents")}>
            {t("agentWork.openTeam")}
          </a>
        </div>
      </div>
    );
  }
  return (
    <div className="page-body agent-work-body">
      {notice && (
        <p className="project-entry-status" role="alert">
          {notice}
        </p>
      )}
      {prepared ? (
        <AgentWorkApproval
          approval={prepared.approval}
          checkout={prepared.request.checkout}
          pending={pending}
          onBack={edit}
          onStart={start}
        />
      ) : (
        <form className="project-entry-form" onSubmit={(event) => void preview(event)}>
          {predecessor && (
            <p className="page-note">
              {t("agentWork.reviewing")}{" "}
              <a className="text-link" href={agentWorkHref(predecessor.id)}>
                {predecessor.title}
              </a>
            </p>
          )}
          <div className="project-entry-columns">
            <div className="project-entry-field">
              <label htmlFor="work-agent-picker">{t("agentWork.agent")}</label>
              <Picker
                label={t("agentWork.agent")}
                triggerId="work-agent-picker"
                triggerClassName="project-entry-picker"
                trigger={chosenAgent?.name ?? t("agentWork.chooseAgent")}
                value={draft.agent_id}
                disabled={pending}
                searchLabel={t("agentWork.searchAgents")}
                emptyLabel={t("picker.noMatches")}
                groups={[
                  {
                    options: agents.data.agents.map((agent) => ({
                      id: agent.id,
                      label: agent.name,
                      icon: <TeamAgentAvatar avatar={agent.avatar} name={agent.name} />,
                      detail: agent.description || undefined,
                    })),
                  },
                ]}
                onSelect={(agent_id) => {
                  if (agent_id !== draft.agent_id) update({ agent_id });
                }}
              />
            </div>
            {!predecessor && (
              <label>
                {t("agentWork.taskType")}
                {/* trellin-native: Fixed task-type enum inside the agent-work form with native keyboard navigation. */}
                <select value={draft.mode} onChange={(event) => update({ mode: event.target.value as AgentWorkMode })}>
                  {AGENT_WORK_MODES.map((mode) => (
                    <option key={mode} value={mode}>
                      {t(`agentWork.mode.${mode}`)}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          {draft.mode === "review" && !predecessor && (
            <div className="project-entry-field">
              <label htmlFor="work-delivery-picker">{t("agentWork.inputDelivery")}</label>
              <Picker
                label={t("agentWork.inputDelivery")}
                triggerId="work-delivery-picker"
                triggerClassName="project-entry-picker"
                trigger={
                  chosenDelivery?.title ?? t(candidates.length ? "agentWork.chooseDelivery" : "agentWork.noDeliveries")
                }
                value={draft.predecessor_id}
                disabled={pending || !candidates.length}
                searchLabel={t("agentWork.searchDeliveries")}
                emptyLabel={t("picker.noMatches")}
                groups={[
                  {
                    options: candidates.map((candidate) => ({
                      id: candidate.id,
                      label: candidate.title,
                      detail: candidate.agent_name,
                    })),
                  },
                ]}
                onSelect={(predecessor_id) => {
                  if (predecessor_id !== draft.predecessor_id) update({ predecessor_id });
                }}
              />
            </div>
          )}
          <label>
            {t("agentWork.taskTitle")}
            <input
              required
              maxLength={160}
              value={draft.title}
              onChange={(event) => update({ title: event.target.value })}
            />
          </label>
          <label>
            {t("agentWork.instructions")}
            <textarea
              rows={4}
              required
              maxLength={6000}
              value={draft.instructions}
              onChange={(event) => update({ instructions: event.target.value })}
            />
          </label>
          <label>
            {t("agentWork.criteria")}
            <textarea
              rows={2}
              required
              maxLength={4000}
              value={draft.criteria}
              onChange={(event) => update({ criteria: event.target.value })}
            />
          </label>
          {requiresSource && (
            <>
              <div className="project-entry-columns">
                <label>
                  {t("agentWork.checkout")}
                  <input
                    required
                    maxLength={400}
                    placeholder="inputs/example"
                    value={draft.checkout}
                    onChange={(event) => update({ checkout: event.target.value })}
                  />
                </label>
                <label>
                  {t("agentWork.baseRevision")}
                  <input
                    required
                    maxLength={64}
                    spellCheck={false}
                    value={draft.revision}
                    onChange={(event) => update({ revision: event.target.value })}
                  />
                </label>
              </div>
              <label>
                {t("agentWork.files")}
                <textarea
                  rows={3}
                  required
                  spellCheck={false}
                  value={draft.files}
                  onChange={(event) => update({ files: event.target.value })}
                />
              </label>
              <p className="page-note">{t("agentWork.sourceHint")}</p>
            </>
          )}
          <div className="project-entry-buttons">
            <Button unstyled type="submit" className="button primary" disabled={pending || selectionIncomplete}>
              {t(pending ? "common.loading" : "agentWork.preview")}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
