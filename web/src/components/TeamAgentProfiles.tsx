import { Button } from "../ui/Button";
import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { ApiError } from "../api/client";
import {
  connectionChoiceLabel,
  connectionModelLabel,
  dispatchableConnection,
  useModelConnections,
  type ModelConnection,
} from "../api/modelConnections";
import {
  AGENT_AVATARS,
  useGenerateTeamAgentDraft,
  usePreviewTeamAgentDraft,
  useSaveTeamAgent,
  useTeamAgents,
  type TeamAgent,
  type TeamAgentDraftPreview,
  type TeamAgentSuggestedSkill,
} from "../api/teamAgents";
import { useTeamSkills } from "../api/teamSkills";
import { AgentTemplateList, RecommendedSkillsList, agentDraft, type AgentTemplateId } from "./AgentTemplates";
import { destinationHref } from "../shell/spaces";
import { ModelConnections } from "./ModelConnections";
import { TeamAgentAvatar } from "./TeamAgentAvatar";
import "../styles/team-agent-profiles.css";

const EMPTY_CONNECTIONS: ModelConnection[] = [];
const STARTER_SLOTS = [0, 1, 2] as const;

export function runtimeStatus(t: TFunction, connection?: ModelConnection) {
  if (!connection || !dispatchableConnection(connection)) return t("teamAgents.unavailableRuntime");
  return t(`modelConnections.status.${connection.status}`);
}

function RuntimeIdentity({ connection }: { connection: ModelConnection }) {
  const { t } = useTranslation();
  const label = connectionChoiceLabel(t, connection);
  const model = connectionModelLabel(t, connection);
  return (
    <span>
      <strong>{label}</strong>
      {!label.endsWith(` · ${model}`) && <span className="team-secondary">{model}</span>}
    </span>
  );
}

export function TeamAgentProfiles({ session }: { session: string }) {
  const { t, i18n } = useTranslation();
  const heading = useId();
  const profiles = useTeamAgents(session);
  const connections = useModelConnections(session);
  const returnFocus = useRef<HTMLButtonElement>(null);
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<TeamAgent | null>(null);
  const runtimes = new Map(connections.data?.connections.map((connection) => [connection.id, connection]));
  const agents = profiles.data?.agents ?? [];
  const needle = query.trim().toLocaleLowerCase();
  const filtered = agents
    .filter((agent) => [agent.name, agent.description].some((value) => value.toLocaleLowerCase().includes(needle)))
    .sort((a, b) => a.name.localeCompare(b.name, i18n.language));

  function addAgent(button: HTMLButtonElement) {
    returnFocus.current = button;
    setNotice("");
    setEditing(agentDraft(t));
  }

  return (
    <section className="page-body team-body team-agent-profiles" aria-labelledby={heading}>
      <header className="team-heading">
        <h3 id={heading}>{t("teamAgents.title")}</h3>
        <Button
          unstyled
          type="button"
          className="button primary"
          disabled={profiles.isError}
          onClick={(event) => addAgent(event.currentTarget)}
        >
          {t("teamAgents.add")}
        </Button>
      </header>
      <p role={notice ? "status" : undefined} aria-live="polite" className="team-agent-feedback">
        {profiles.isPending
          ? t("common.loading")
          : profiles.isError
            ? t("teamAgents.listFailed")
            : notice || (!agents.length ? t("teamAgents.empty") : "")}
      </p>
      {profiles.isError && (
        <div className="choices">
          <Button unstyled type="button" className="button" onClick={() => void profiles.refetch()}>
            {t("teamAgents.retry")}
          </Button>
        </div>
      )}
      {agents.length > 0 && (
        <div className="team-tools">
          <label className="search-field">
            <input
              type="search"
              placeholder={t("teamAgents.search")}
              aria-label={t("teamAgents.search")}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
          </label>
        </div>
      )}
      {filtered.length > 0 ? (
        <div className="table-wrap">
          <table className="table team-table team-agent-table">
            <thead>
              <tr>
                <th scope="col">{t("team.name")}</th>
                <th scope="col">{t("teamAgents.runtime")}</th>
                <th scope="col">{t("team.connectionStatus")}</th>
                <th scope="col">{t("team.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((agent) => {
                const runtime = runtimes.get(agent.connection_id);
                return (
                  <tr key={agent.id}>
                    <th scope="row">
                      <span className="team-agent-identity">
                        <TeamAgentAvatar avatar={agent.avatar} name={agent.name} />
                        <span>
                          <a className="team-agent-name" href={destinationHref("team", "agent/" + agent.id)}>
                            {agent.name}
                          </a>
                          {agent.description && <span className="team-secondary">{agent.description}</span>}
                        </span>
                      </span>
                    </th>
                    <td>{runtime ? <RuntimeIdentity connection={runtime} /> : t("team.unknown")}</td>
                    <td>
                      {connections.isPending
                        ? t("common.loading")
                        : connections.isError
                          ? t("teamAgents.runtimesFailed")
                          : runtimeStatus(t, runtime)}
                    </td>
                    <td>
                      <div className="team-agent-work-actions">
                        <a
                          className="button"
                          href={destinationHref("chat", "employee/" + agent.id)}
                          aria-label={t("teamAgents.openChatNamed", { name: agent.name })}
                        >
                          {t("teamAgents.openChat")}
                        </a>
                        <a
                          className="button"
                          href={destinationHref("agent-work", "new/agent/" + agent.id)}
                          aria-label={t("agentWork.assignNamed", { name: agent.name })}
                        >
                          {t("agentWork.assign")}
                        </a>
                        <Button
                          unstyled
                          type="button"
                          className="button"
                          aria-label={t("teamAgents.editNamed", { name: agent.name })}
                          onClick={(event) => {
                            returnFocus.current = event.currentTarget;
                            setNotice("");
                            setEditing(agent);
                          }}
                        >
                          {t("teamAgents.edit")}
                        </Button>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      ) : agents.length > 0 ? (
        <p className="team-agent-feedback">{t("team.noResults")}</p>
      ) : null}
      {editing && (
        <TeamAgentWizard
          session={session}
          initial={editing}
          initialStep={editing.revision ? "details" : "role"}
          onClose={() => {
            setEditing(null);
            returnFocus.current?.focus();
          }}
          onSaved={(agent) => {
            setQuery("");
            setNotice(t("teamAgents.saved", { name: agent.name }));
          }}
        />
      )}
    </section>
  );
}

type WizardStep = "role" | "ai-draft" | "runtime" | "details";

export function TeamAgentWizard({
  session,
  initial,
  initialStep,
  onSaved,
  onClose,
}: {
  session: string;
  initial: TeamAgent;
  /** A new Agent starts with the role choice; a template opens on details with a working connection chosen. */
  initialStep: WizardStep;
  onSaved: (agent: TeamAgent) => void;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const runtimeManagement = useRef<HTMLButtonElement>(null);
  const submitting = useRef(false);
  const title = useId();
  const [step, setStep] = useState(initialStep);
  const [selectedTemplate, setSelectedTemplate] = useState<AgentTemplateId | undefined>(undefined);
  const [aiSuggestedSkills, setAiSuggestedSkills] = useState<TeamAgentSuggestedSkill[] | undefined>(undefined);
  const [aiGoal, setAiGoal] = useState("");
  const [aiConstraints, setAiConstraints] = useState("");
  const [aiPreview, setAiPreview] = useState<TeamAgentDraftPreview | null>(null);
  const [aiError, setAiError] = useState("");
  const [draft, setDraft] = useState(initial);
  const [failure, setFailure] = useState("");
  const [managing, setManaging] = useState(false);
  const connections = useModelConnections(session);
  const skillsLibrary = useTeamSkills(session);
  const previewDraft = usePreviewTeamAgentDraft(session);
  const generateDraft = useGenerateTeamAgentDraft(session);
  const save = useSaveTeamAgent(session);
  const runtimes = connections.data?.connections ?? EMPTY_CONNECTIONS;
  const available = runtimes.filter(dispatchableConnection);
  const runtime = available.find((connection) => connection.id === draft.connection_id);
  const ready = Boolean(runtime) && !connections.isError;
  const busy = save.isPending;
  const validName = Boolean(draft.name.trim());
  const invalidName = !validName && draft.name.length > 0;

  useLayoutEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
    heading.current?.focus();
  }, [step]);

  function update(values: Partial<TeamAgent>) {
    setDraft((current) => ({ ...current, ...values }));
    setFailure("");
  }

  function changeStep(next: WizardStep) {
    setFailure("");
    setStep(next);
  }

  // #323: a new Agent uses the first working connection, so a template needs only a review and Save.
  // Without one, the connection step explains how to add it.
  const firstAvailable = available[0]?.id;
  const loaded = connections.isSuccess;
  useEffect(() => {
    if (step !== "details" || initial.revision || draft.connection_id || !loaded) return;
    if (firstAvailable) setDraft((current) => ({ ...current, connection_id: firstAvailable }));
    else setStep("runtime");
  }, [step, initial.revision, draft.connection_id, loaded, firstAvailable]);

  function chooseTemplate(template?: AgentTemplateId) {
    const filled = agentDraft(t, template);
    setSelectedTemplate(template);
    setAiSuggestedSkills(undefined);
    setDraft((current) => ({ ...filled, id: current.id, connection_id: current.connection_id }));
    changeStep("details");
  }

  function toggleSkill(slug: string) {
    setDraft((current) => {
      const existing = current.skills ?? [];
      const next = existing.includes(slug) ? existing.filter((item) => item !== slug) : [...existing, slug];
      return { ...current, skills: next };
    });
  }

  function continueManuallyFromAi() {
    setAiError("");
    const combinedInstructions = [aiGoal.trim(), aiConstraints.trim()].filter(Boolean).join("\n");
    setDraft((current) => ({
      ...current,
      connection_id: current.connection_id || firstAvailable || "",
      description: current.description || aiGoal.trim().slice(0, 400),
      instructions: current.instructions || combinedInstructions,
    }));
    changeStep("details");
  }

  async function requestAiPreview() {
    if (!aiGoal.trim()) {
      setAiError(t("agentTemplates.aiDraft.goalRequired"));
      return;
    }
    const targetConn = draft.connection_id || firstAvailable;
    if (!targetConn) {
      setAiError(t("agentTemplates.aiDraft.connectionUnavailable"));
      return;
    }
    setAiError("");
    try {
      const locale = i18n.language.startsWith("zh") ? "zh-CN" : "en";
      const { preview } = await previewDraft.mutateAsync({
        goal: aiGoal.trim(),
        constraints: aiConstraints.trim() || undefined,
        connection_id: targetConn,
        locale,
      });
      setAiPreview(preview);
    } catch {
      setAiPreview(null);
      setAiError(t("agentTemplates.aiDraft.failedPreserved"));
    }
  }

  async function confirmAiGenerate() {
    if (!aiPreview) return;
    setAiError("");
    try {
      const locale = i18n.language.startsWith("zh") ? "zh-CN" : "en";
      const { draft: generated } = await generateDraft.mutateAsync({
        goal: aiGoal.trim(),
        constraints: aiConstraints.trim() || undefined,
        connection_id: aiPreview.connection_id,
        locale,
        payload_sha256: aiPreview.payload_sha256,
        approved: true,
      });
      setSelectedTemplate(undefined);
      setAiSuggestedSkills(generated.suggested_skills);
      setDraft((current) => ({
        ...current,
        connection_id: generated.connection_id,
        name: generated.name,
        description: generated.description,
        avatar: generated.avatar,
        instructions: generated.instructions,
        starters: generated.starters,
      }));
      setAiPreview(null);
      changeStep("details");
    } catch {
      setAiError(t("agentTemplates.aiDraft.failedPreserved"));
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (step !== "details" || submitting.current) return;
    if (!ready) {
      setFailure(t("teamAgents.connectionChanged"));
      return;
    }
    if (!validName) {
      setFailure(t("teamAgents.nameRequired"));
      return;
    }
    submitting.current = true;
    setFailure("");
    try {
      const payload: TeamAgent = {
        ...draft,
        name: draft.name.trim(),
        description: draft.description.trim(),
        instructions: draft.instructions.trim(),
        starters: draft.starters.map((value) => value.trim()).filter(Boolean),
      };
      if (draft.skills?.length) payload.skills = draft.skills;
      else delete payload.skills;
      const { agent } = await save.mutateAsync(payload);
      onSaved(agent);
      dialog.current?.close();
    } catch (error) {
      const code = error instanceof ApiError ? (error.code ?? error.message) : "";
      setFailure(
        t(`teamAgents.errors.${code.replace(/^team_agents\./, "")}`, { defaultValue: t("teamAgents.saveFailed") }),
      );
      if (code === "team_agents.connection_unavailable") void connections.refetch();
    } finally {
      submitting.current = false;
    }
  }

  return (
    <>
      <dialog
        ref={dialog}
        className="project-entry team-agent-dialog"
        aria-labelledby={title}
        onClose={onClose}
        onCancel={(event) => {
          if (submitting.current) event.preventDefault();
        }}
      >
        <header className="project-entry-head">
          <h2 ref={heading} id={title} tabIndex={-1}>
            {t(
              step === "role"
                ? "agentTemplates.chooseRole"
                : step === "ai-draft"
                  ? "agentTemplates.aiDraft.heading"
                  : step === "runtime"
                    ? "teamAgents.chooseRuntime"
                    : "teamAgents.configure",
            )}
          </h2>
          {step === "details" && draft.name.trim() && <TeamAgentAvatar avatar={draft.avatar} name={draft.name} />}
        </header>
        <form className="project-entry-body project-entry-form" onSubmit={(event) => void submit(event)}>
          {step === "role" ? (
            <>
              <p className="project-entry-note">{t("agentTemplates.intro")}</p>
              <AgentTemplateList onChoose={chooseTemplate} />
              <div className="choices">
                <Button
                  unstyled
                  type="button"
                  className="button primary"
                  onClick={() => {
                    setAiError("");
                    setAiPreview(null);
                    changeStep("ai-draft");
                  }}
                >
                  {t("agentTemplates.aiDraft.openButton")}
                </Button>
                <Button unstyled type="button" className="button" onClick={() => chooseTemplate()}>
                  {t("agentTemplates.blank")}
                </Button>
              </div>
            </>
          ) : step === "ai-draft" ? (
            <div className="agent-ai-draft">
              <p className="project-entry-note">{t("agentTemplates.aiDraft.intro")}</p>
              <label>
                {t("agentTemplates.aiDraft.goalLabel")}
                <textarea
                  rows={3}
                  maxLength={800}
                  value={aiGoal}
                  placeholder={t("agentTemplates.aiDraft.goalPlaceholder")}
                  onChange={(event) => {
                    setAiGoal(event.target.value);
                    setAiPreview(null);
                    setAiError("");
                  }}
                />
              </label>
              <label>
                {t("agentTemplates.aiDraft.constraintsLabel")}
                <textarea
                  rows={2}
                  maxLength={800}
                  value={aiConstraints}
                  placeholder={t("agentTemplates.aiDraft.constraintsPlaceholder")}
                  onChange={(event) => {
                    setAiConstraints(event.target.value);
                    setAiPreview(null);
                    setAiError("");
                  }}
                />
              </label>
              <div className="choices">
                <Button
                  unstyled
                  type="button"
                  className="button primary"
                  disabled={connections.isPending || previewDraft.isPending || generateDraft.isPending}
                  onClick={() => void requestAiPreview()}
                >
                  {t("agentTemplates.aiDraft.previewButton")}
                </Button>
                <Button unstyled type="button" className="button" onClick={continueManuallyFromAi}>
                  {t("agentTemplates.aiDraft.continueManual")}
                </Button>
              </div>
              {aiError && (
                <p role="alert" className="project-entry-status">
                  {aiError}
                </p>
              )}
              {aiPreview && (
                <section className="agent-ai-preview" aria-label={t("agentTemplates.aiDraft.previewHeading")}>
                  <strong>{t("agentTemplates.aiDraft.previewHeading")}</strong>
                  <p className="project-entry-note">
                    {t(
                      aiPreview.external
                        ? "agentTemplates.aiDraft.externalNotice"
                        : "agentTemplates.aiDraft.localNotice",
                      { recipient: aiPreview.recipient },
                    )}
                  </p>
                  <pre className="agent-ai-payload">{aiPreview.payload_preview}</pre>
                  <div className="choices">
                    <Button
                      unstyled
                      type="button"
                      className="button primary"
                      disabled={generateDraft.isPending}
                      onClick={() => void confirmAiGenerate()}
                    >
                      {t(
                        aiPreview.requires_approval
                          ? "agentTemplates.aiDraft.approveAndGenerate"
                          : "agentTemplates.aiDraft.generate",
                      )}
                    </Button>
                    <Button unstyled type="button" className="button" onClick={() => setAiPreview(null)}>
                      {t("common.cancel")}
                    </Button>
                  </div>
                </section>
              )}
            </div>
          ) : step === "runtime" ? (
            <>
              {connections.isPending && <p aria-live="polite">{t("common.loading")}</p>}
              {connections.isError && <p role="alert">{t("teamAgents.runtimesFailed")}</p>}
              {connections.isSuccess && !available.length && (
                <p className="project-entry-note">{t("teamAgents.noRuntime")}</p>
              )}
              {runtimes.length > 0 && (
                <fieldset className="team-agent-runtime-list">
                  <legend className="sr-only">{t("teamAgents.runtime")}</legend>
                  {runtimes.map((connection) => (
                    <label className="team-agent-runtime" key={connection.id}>
                      <input
                        type="radio"
                        name="team-agent-runtime"
                        value={connection.id}
                        disabled={!dispatchableConnection(connection)}
                        checked={connection.id === draft.connection_id}
                        onChange={() => update({ connection_id: connection.id })}
                      />
                      <RuntimeIdentity connection={connection} />
                      <span className="team-agent-runtime-status">{runtimeStatus(t, connection)}</span>
                    </label>
                  ))}
                </fieldset>
              )}
              <div className="choices">
                <Button
                  unstyled
                  type="button"
                  ref={runtimeManagement}
                  className="button"
                  onClick={() => setManaging(true)}
                >
                  {t("teamAgents.manageRuntimes")}
                </Button>
                {connections.isError && (
                  <Button unstyled type="button" className="button" onClick={() => void connections.refetch()}>
                    {t("teamAgents.retry")}
                  </Button>
                )}
              </div>
            </>
          ) : (
            <>
              <p className="project-entry-note">
                {runtime
                  ? t("teamAgents.runtimeSummary", {
                      runtime: t(`team.providers.${runtime.provider}`, { defaultValue: runtime.provider }),
                      model: connectionModelLabel(t, runtime),
                    })
                  : t(connections.isPending ? "common.loading" : "teamAgents.connectionChanged")}
              </p>
              <div className="project-entry-columns">
                <label>
                  {t("team.name")}
                  <input
                    value={draft.name}
                    onChange={(event) => update({ name: event.target.value })}
                    required
                    maxLength={80}
                    aria-invalid={invalidName || undefined}
                    disabled={busy}
                  />
                </label>
                <div className="team-agent-field">
                  <span id={`${title}-avatar`} className="team-agent-field-label">
                    {t("teamAgents.avatar")}
                  </span>
                  <div role="radiogroup" aria-labelledby={`${title}-avatar`} className="team-agent-avatar-picker">
                    {AGENT_AVATARS.map((avatar) => {
                      const selected = draft.avatar === avatar;
                      const label = t(`teamAgents.avatars.${avatar}`);
                      return (
                        <Button
                          key={avatar}
                          unstyled
                          type="button"
                          role="radio"
                          aria-checked={selected}
                          aria-label={label}
                          title={label}
                          className="team-agent-avatar-choice"
                          data-selected={selected || undefined}
                          disabled={busy}
                          onClick={() => update({ avatar })}
                        >
                          <TeamAgentAvatar avatar={avatar} name={draft.name || label} />
                          <span className="team-agent-avatar-label">{label}</span>
                        </Button>
                      );
                    })}
                  </div>
                </div>
              </div>
              <RecommendedSkillsList
                template={selectedTemplate}
                suggestedSkills={aiSuggestedSkills}
                librarySkills={skillsLibrary.data?.skills}
                selectedSkills={draft.skills ?? []}
                onToggleSkill={toggleSkill}
              />
              <label>
                {t("teamAgents.description")}
                <textarea
                  value={draft.description}
                  onChange={(event) => update({ description: event.target.value })}
                  maxLength={400}
                  rows={2}
                  disabled={busy}
                />
              </label>
              <label>
                {t("teamAgents.instructions")}
                <textarea
                  value={draft.instructions}
                  onChange={(event) => update({ instructions: event.target.value })}
                  maxLength={8000}
                  rows={4}
                  disabled={busy}
                />
              </label>
              <fieldset className="team-agent-starters">
                <legend>{t("teamAgents.starters")}</legend>
                {STARTER_SLOTS.map((index) => (
                  <label key={index}>
                    {t("teamAgents.starter", { number: index + 1 })}
                    <input
                      value={draft.starters[index] ?? ""}
                      onChange={(event) => {
                        const starters = STARTER_SLOTS.map((slot) =>
                          index === slot ? event.target.value : (draft.starters[slot] ?? ""),
                        );
                        update({ starters });
                      }}
                      maxLength={240}
                      disabled={busy}
                    />
                  </label>
                ))}
              </fieldset>
              <p className="project-entry-note">{t("teamAgents.scope")}</p>
            </>
          )}
          {(failure || (step === "details" && invalidName)) && (
            <p role="alert" className="project-entry-status">
              {failure || t("teamAgents.nameRequired")}
            </p>
          )}
          <footer className="team-agent-footer">
            {step === "details" && (
              <Button unstyled className="button" type="button" disabled={busy} onClick={() => changeStep("runtime")}>
                {t("teamAgents.back")}
              </Button>
            )}
            {step === "ai-draft" && (
              <Button unstyled className="button" type="button" onClick={() => changeStep("role")}>
                {t("teamAgents.back")}
              </Button>
            )}
            {step === "runtime" && !initial.revision && (
              <Button unstyled className="button" type="button" onClick={() => changeStep("role")}>
                {t("teamAgents.back")}
              </Button>
            )}
            <span className="team-agent-footer-spacer" />
            <Button
              unstyled
              className="button"
              type="button"
              disabled={busy}
              onClick={() => {
                if (!submitting.current) dialog.current?.close();
              }}
            >
              {t("common.cancel")}
            </Button>
            {step === "role" || step === "ai-draft" ? null : step === "runtime" ? (
              <Button
                unstyled
                className="button primary"
                type="button"
                disabled={!ready}
                onClick={(event) => {
                  event.preventDefault();
                  changeStep("details");
                }}
              >
                {t("teamAgents.next")}
              </Button>
            ) : (
              <Button unstyled className="button primary" type="submit" disabled={busy || !ready || !validName}>
                {t(busy ? "teamAgents.saving" : initial.revision ? "teamAgents.save" : "teamAgents.create")}
              </Button>
            )}
          </footer>
        </form>
      </dialog>
      {managing && (
        <ModelConnections
          session={session}
          onClose={() => {
            setManaging(false);
            runtimeManagement.current?.focus();
          }}
        />
      )}
    </>
  );
}
