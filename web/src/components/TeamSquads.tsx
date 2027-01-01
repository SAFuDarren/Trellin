import { Button } from "../ui/Button";
import { useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import { dispatchableConnection } from "../api/modelConnections";
import { useTeamAgents, type TeamAgent } from "../api/teamAgents";
import {
  ADVANCEMENT_POLICIES,
  EXECUTE_AND_REVIEW,
  PROMOTION_POLICIES,
  SQUAD_ROLES,
  useDeleteMethodologyPreset,
  useSaveMethodologyPreset,
  useSaveSquad,
  useSquadConnections,
  useTeamSquads,
  type AdvancementPolicy,
  type MethodologyPreset,
  type MethodologyPresetDraft,
  type PromotionPolicy,
  type RoleGuidance,
  type Squad,
  type SquadConnection,
  type SquadTemplate,
} from "../api/teamSquads";
import { destinationHref } from "../shell/spaces";

function getRoster(agents: TeamAgent[], connections: SquadConnection[]) {
  const available = new Set(connections.filter(dispatchableConnection).map(({ id }) => id));
  return {
    agents: new Map(agents.map((agent) => [agent.id, agent])),
    available: new Set(agents.filter(({ connection_id }) => available.has(connection_id)).map(({ id }) => id)),
  };
}

type Roster = ReturnType<typeof getRoster>;

function roleError(squad: Squad, roster: Roster | undefined, requireSelection: boolean): string | undefined {
  if (squad.executor_id && squad.executor_id === squad.reviewer_id) return "distinct_roles_required";
  for (const role of SQUAD_ROLES) {
    const id = squad[`${role}_id`];
    if (!id) {
      if (requireSelection) return `${role}_required`;
    } else if (roster && !roster.agents.has(id)) {
      return `${role}_missing`;
    } else if (roster && !roster.available.has(id)) {
      return `${role}_connection_unavailable`;
    }
  }
  if (squad.proposer_id) {
    if (roster && !roster.agents.has(squad.proposer_id)) return "proposer_missing";
    if (roster && !roster.available.has(squad.proposer_id)) return "proposer_connection_unavailable";
  }
}

function cleanSquadPayload(draft: Squad, name: string): Squad {
  const payload: Squad = {
    id: draft.id,
    revision: draft.revision,
    name,
    template_id: draft.template_id,
    template_version: draft.template_version,
    executor_id: draft.executor_id,
    reviewer_id: draft.reviewer_id,
  };
  if (draft.proposer_id) payload.proposer_id = draft.proposer_id;
  if (draft.methodology_preset_id) payload.methodology_preset_id = draft.methodology_preset_id;
  if (draft.advancement_policy) payload.advancement_policy = draft.advancement_policy;
  if (draft.promotion_policy) payload.promotion_policy = draft.promotion_policy;
  if (draft.role_guidance) {
    const cleaned: RoleGuidance = {};
    for (const role of ["proposer", "executor", "reviewer"] as const) {
      const text = draft.role_guidance[role]?.trim();
      if (text) cleaned[role] = text;
    }
    if (Object.keys(cleaned).length > 0) payload.role_guidance = cleaned;
  }
  return payload;
}

function unauthorized(error: unknown) {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}

function saveError(error: unknown) {
  if (unauthorized(error)) return "not_authorized";
  if (!(error instanceof ApiError)) return "save_failed";
  const code = error.code ?? error.message;
  return code.startsWith("team_squads.") ? code.slice("team_squads.".length) : "save_failed";
}

export function TeamSquads({ session }: { session: string }) {
  const { t, i18n } = useTranslation();
  const snapshot = useTeamSquads(session);
  const profiles = useTeamAgents(session);
  const connections = useSquadConnections(session);
  const deletePreset = useDeleteMethodologyPreset(session);
  const [editing, setEditing] = useState<Squad | null>(null);
  const [editingPreset, setEditingPreset] = useState<MethodologyPresetDraft | null>(null);
  const [notice, setNotice] = useState("");
  const returnFocus = useRef<HTMLButtonElement>(null);
  const supported = snapshot.data?.templates.find(({ id, version }) => id === EXECUTE_AND_REVIEW && version === 1);
  const squads = [...(snapshot.data?.squads ?? [])].sort((a, b) => a.name.localeCompare(b.name, i18n.language));
  const presets = snapshot.data?.presets ?? [];
  const roster =
    profiles.isSuccess && connections.isSuccess
      ? getRoster(profiles.data.agents, connections.data.connections)
      : undefined;
  const rosterFailed = profiles.isError || connections.isError;
  const template =
    editing?.template_id === supported?.id && editing?.template_version === supported?.version ? supported : undefined;

  async function refreshRoster() {
    const [agents, models] = await Promise.all([profiles.refetch(), connections.refetch()]);
    return agents.isSuccess && models.isSuccess ? getRoster(agents.data.agents, models.data.connections) : undefined;
  }

  function openEditor(squad: Squad, button: HTMLButtonElement) {
    returnFocus.current = button;
    setEditing(squad);
    setNotice("");
  }

  function openPresetEditor(preset: MethodologyPresetDraft, button: HTMLButtonElement) {
    returnFocus.current = button;
    setEditingPreset(preset);
    setNotice("");
  }

  function agentName(id: string) {
    return (
      profiles.data?.agents.find((agent) => agent.id === id)?.name ??
      t(profiles.isSuccess ? "teamSquads.missingAgent" : "team.unknown")
    );
  }

  function presetName(id: string) {
    const preset = presets.find((item) => item.id === id);
    if (!preset) return t("team.unknown");
    return preset.builtin
      ? t(`teamSquads.builtinPresets.${preset.id}.name`, { defaultValue: preset.name })
      : preset.name;
  }

  return (
    <div className="page-body team-body">
      <div className="team-heading">
        <Button
          unstyled
          type="button"
          className="button primary"
          disabled={!supported || snapshot.isError}
          onClick={(event) => {
            if (!supported) return;
            openEditor(
              {
                id: crypto.randomUUID(),
                revision: 0,
                name: "",
                template_id: supported.id,
                template_version: supported.version,
                executor_id: "",
                reviewer_id: "",
              },
              event.currentTarget,
            );
          }}
        >
          {t("teamSquads.add")}
        </Button>
      </div>
      {notice && <p role="status">{notice}</p>}
      {snapshot.isPending && <p role="status">{t("common.loading")}</p>}
      {snapshot.isError && (
        <div className="project-entry-buttons">
          <p role="alert">
            {t(unauthorized(snapshot.error) ? "teamSquads.errors.not_authorized" : "teamSquads.listFailed")}
          </p>
          <Button unstyled type="button" className="button" onClick={() => void snapshot.refetch()}>
            {t("teamAgents.retry")}
          </Button>
        </div>
      )}
      {snapshot.isSuccess && !supported && <p role="alert">{t("teamSquads.errors.template_unavailable")}</p>}
      {roster && roster.available.size < 2 && (
        <p className="inline-note">
          {t("teamSquads.needTwoAgents")} <a href={destinationHref("team", "agents")}>{t("team.pages.agents")}</a>
          {" · "}
          <a href={destinationHref("team", "models")}>{t("team.pages.models")}</a>
        </p>
      )}
      {snapshot.isSuccess && !squads.length && <p className="team-empty">{t("teamSquads.empty")}</p>}
      {squads.length > 0 && (
        <div className="table-wrap">
          <table className="table team-table team-agent-table">
            <thead>
              <tr>
                <th scope="col">{t("team.name")}</th>
                <th scope="col">{t("teamSquads.roles.executor")}</th>
                <th scope="col">{t("teamSquads.roles.reviewer")}</th>
                <th scope="col">{t("team.actions")}</th>
              </tr>
            </thead>
            <tbody>
              {squads.map((squad) => {
                const extras = [
                  squad.proposer_id ? `${t("teamSquads.roles.proposer")}: ${agentName(squad.proposer_id)}` : null,
                  squad.methodology_preset_id ? presetName(squad.methodology_preset_id) : null,
                  squad.promotion_policy ? t(`teamSquads.promotionPolicies.${squad.promotion_policy}`) : null,
                ].filter(Boolean);
                return (
                  <tr key={squad.id}>
                    <th scope="row">
                      {squad.name}
                      <span className="team-secondary">
                        {t(squad.template_id === EXECUTE_AND_REVIEW ? "teamSquads.preset" : "team.unknown")}
                        {extras.length > 0 ? ` · ${extras.join(" · ")}` : ""}
                      </span>
                    </th>
                    <td>{agentName(squad.executor_id)}</td>
                    <td>{agentName(squad.reviewer_id)}</td>
                    <td>
                      <Button
                        unstyled
                        type="button"
                        className="button"
                        aria-label={t("teamSquads.editNamed", { name: squad.name })}
                        onClick={(event) => openEditor(squad, event.currentTarget)}
                      >
                        {t("teamAgents.edit")}
                      </Button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {snapshot.isSuccess && presets.length > 0 && (
        <section className="squad-presets-section" aria-label={t("teamSquads.presets.title")}>
          <div className="team-heading">
            <h3>{t("teamSquads.presets.title")}</h3>
            <Button
              unstyled
              type="button"
              className="button"
              onClick={(event) =>
                openPresetEditor(
                  {
                    id: crypto.randomUUID(),
                    revision: 0,
                    name: "",
                    summary: "",
                    proposer_rules: "",
                    executor_rules: "",
                    reviewer_rules: "",
                  },
                  event.currentTarget,
                )
              }
            >
              {t("teamSquads.presets.add")}
            </Button>
          </div>
          <p className="inline-note">{t("teamSquads.presets.description")}</p>
          <div className="table-wrap">
            <table className="table team-table team-agent-table">
              <thead>
                <tr>
                  <th scope="col">{t("team.name")}</th>
                  <th scope="col">{t("teamSquads.presets.summary")}</th>
                  <th scope="col">{t("team.actions")}</th>
                </tr>
              </thead>
              <tbody>
                {presets.map((preset) => {
                  const title = preset.builtin
                    ? t(`teamSquads.builtinPresets.${preset.id}.name`, { defaultValue: preset.name })
                    : preset.name;
                  const summary = preset.builtin
                    ? t(`teamSquads.builtinPresets.${preset.id}.summary`, { defaultValue: preset.summary })
                    : preset.summary;
                  return (
                    <tr key={preset.id}>
                      <th scope="row">
                        {title}
                        <span className="team-secondary">
                          {t(preset.builtin ? "teamSquads.presets.builtin" : "teamSquads.presets.custom")}
                        </span>
                      </th>
                      <td>{summary || "—"}</td>
                      <td>
                        {preset.builtin ? (
                          <Button
                            unstyled
                            type="button"
                            className="button"
                            onClick={(event) =>
                              openPresetEditor(
                                {
                                  id: crypto.randomUUID(),
                                  revision: 0,
                                  name: `${title} (${t("teamSquads.presets.copySuffix")})`,
                                  summary,
                                  proposer_rules: preset.proposer_rules,
                                  executor_rules: preset.executor_rules,
                                  reviewer_rules: preset.reviewer_rules,
                                },
                                event.currentTarget,
                              )
                            }
                          >
                            {t("teamSquads.presets.customize")}
                          </Button>
                        ) : (
                          <div className="project-entry-buttons">
                            <Button
                              unstyled
                              type="button"
                              className="button"
                              aria-label={t("teamSquads.presets.editNamed", { name: preset.name })}
                              onClick={(event) =>
                                openPresetEditor(
                                  {
                                    id: preset.id,
                                    revision: preset.revision,
                                    name: preset.name,
                                    summary: preset.summary,
                                    proposer_rules: preset.proposer_rules,
                                    executor_rules: preset.executor_rules,
                                    reviewer_rules: preset.reviewer_rules,
                                  },
                                  event.currentTarget,
                                )
                              }
                            >
                              {t("teamAgents.edit")}
                            </Button>
                            <Button
                              unstyled
                              type="button"
                              className="button"
                              disabled={deletePreset.isPending}
                              aria-label={t("teamSquads.presets.deleteNamed", { name: preset.name })}
                              onClick={() => {
                                void deletePreset.mutateAsync(preset.id).then(() => {
                                  setNotice(t("teamSquads.presets.deleted", { name: preset.name }));
                                });
                              }}
                            >
                              {t("teamSquads.presets.delete")}
                            </Button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
      {editing && (
        <SquadEditor
          session={session}
          initial={editing}
          template={template}
          presets={presets}
          roster={roster}
          rosterFailed={rosterFailed}
          refreshRoster={refreshRoster}
          readLatest={async () => {
            const result = await snapshot.refetch();
            return result.isSuccess ? result.data.squads.find(({ id }) => id === editing.id) : undefined;
          }}
          onSaved={(squad) => setNotice(t("teamSquads.saved", { name: squad.name }))}
          onClose={() => {
            setEditing(null);
            returnFocus.current?.focus();
          }}
        />
      )}
      {editingPreset && (
        <MethodologyPresetEditor
          session={session}
          initial={editingPreset}
          onSaved={(preset) => setNotice(t("teamSquads.presets.saved", { name: preset.name }))}
          onClose={() => {
            setEditingPreset(null);
            returnFocus.current?.focus();
          }}
        />
      )}
    </div>
  );
}

function SquadEditor({
  session,
  initial,
  template,
  presets,
  roster,
  rosterFailed,
  refreshRoster,
  readLatest,
  onSaved,
  onClose,
}: {
  session: string;
  initial: Squad;
  template: SquadTemplate | undefined;
  presets: readonly MethodologyPreset[];
  roster: Roster | undefined;
  rosterFailed: boolean;
  refreshRoster: () => Promise<Roster | undefined>;
  readLatest: () => Promise<Squad | undefined>;
  onSaved: (squad: Squad) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const title = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const submitting = useRef(false);
  const [draft, setDraft] = useState(initial);
  const [failure, setFailure] = useState<string>();
  const [reloadFailed, setReloadFailed] = useState(false);
  const [busy, setBusy] = useState(false);
  const save = useSaveSquad(session);
  const conflict = failure === "conflict";
  const notice = failure ?? (!template ? "template_unavailable" : roster && roleError(draft, roster, false));
  const errorId = `${title}-error`;

  useLayoutEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  function update(values: Partial<Squad>) {
    setDraft((current) => ({ ...current, ...values }));
    if (!conflict) setFailure(undefined);
  }

  function updateGuidance(role: "proposer" | "executor" | "reviewer", value: string) {
    setDraft((current) => ({
      ...current,
      role_guidance: { ...(current.role_guidance ?? {}), [role]: value },
    }));
    if (!conflict) setFailure(undefined);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (submitting.current || busy || conflict || !roster || !template) return;
    const name = draft.name.trim();
    if (!name || [...name].length > 80 || /[\p{C}\p{Z}]/u.test(name.replaceAll(" ", ""))) {
      setFailure("invalid_name");
      return;
    }
    const immediateError = roleError(draft, undefined, true);
    if (immediateError) {
      setFailure(immediateError);
      return;
    }

    submitting.current = true;
    setBusy(true);
    setFailure(undefined);
    try {
      const freshRoster = await refreshRoster();
      const bindingError = freshRoster ? roleError(draft, freshRoster, true) : "roster_unavailable";
      if (bindingError) {
        setFailure(bindingError);
        return;
      }
      const { squad } = await save.mutateAsync(cleanSquadPayload(draft, name));
      onSaved(squad);
      dialog.current?.close();
    } catch (error) {
      setFailure(saveError(error));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  async function reload() {
    setBusy(true);
    const latest = await readLatest();
    if (latest) {
      setDraft(latest);
      setFailure(undefined);
    }
    setReloadFailed(!latest);
    setBusy(false);
  }

  const hasWorkflowConfig = Boolean(
    initial.proposer_id ||
      initial.methodology_preset_id ||
      initial.advancement_policy ||
      initial.promotion_policy ||
      initial.role_guidance,
  );

  return (
    <dialog
      ref={dialog}
      className="project-entry"
      aria-labelledby={title}
      onClose={onClose}
      onCancel={(event) => {
        if (busy || submitting.current) event.preventDefault();
      }}
    >
      <header className="project-entry-head">
        <h2 id={title}>{t(initial.revision ? "teamSquads.edit" : "teamSquads.add")}</h2>
      </header>
      <form className="project-entry-body project-entry-form" onSubmit={(event) => void submit(event)} noValidate>
        <label>
          {t("teamSquads.name")}
          <input
            value={draft.name}
            onChange={(event) => update({ name: event.target.value })}
            required
            disabled={busy}
            aria-invalid={notice === "invalid_name" || undefined}
            aria-describedby={notice === "invalid_name" ? errorId : undefined}
          />
        </label>
        <div className="project-entry-columns">
          {SQUAD_ROLES.map((role) => {
            const field = `${role}_id` as const;
            const selected = draft[field];
            const invalid = notice?.startsWith(`${role}_`) || notice === "distinct_roles_required";
            return (
              <label key={role}>
                {t(`teamSquads.roles.${role}`)}
                {/* trellin-native: Required role selector inside the squad editor dialog; avoid opening a second floating layer over Escape. */}
                <select
                  value={selected}
                  onChange={(event) => update({ [field]: event.target.value })}
                  required
                  disabled={busy || !roster}
                  aria-invalid={invalid || undefined}
                  aria-describedby={invalid ? errorId : undefined}
                >
                  <option value="">{t("teamSquads.chooseAgent")}</option>
                  {selected && !roster?.agents.has(selected) && (
                    <option value={selected} disabled>
                      {t(roster ? "teamSquads.missingAgent" : "team.unknown")}
                    </option>
                  )}
                  {[...(roster?.agents.values() ?? [])].map((agent) => (
                    <option key={agent.id} value={agent.id} disabled={!roster?.available.has(agent.id)}>
                      {roster?.available.has(agent.id)
                        ? agent.name
                        : t("teamSquads.unavailableAgent", { name: agent.name })}
                    </option>
                  ))}
                </select>
              </label>
            );
          })}
        </div>
        <details open={hasWorkflowConfig}>
          <summary>{t("teamSquads.workflowConfig")}</summary>
          <div className="project-entry-form">
            <label>
              {t("teamSquads.roles.proposerOptional")}
              {/* trellin-native: Optional proposer selector inside the squad editor dialog; preserve Escape handling and native validation. */}
              <select
                value={draft.proposer_id ?? ""}
                onChange={(event) => update({ proposer_id: event.target.value || undefined })}
                disabled={busy || !roster}
              >
                <option value="">{t("teamSquads.noProposer")}</option>
                {draft.proposer_id && !roster?.agents.has(draft.proposer_id) && (
                  <option value={draft.proposer_id} disabled>
                    {t(roster ? "teamSquads.missingAgent" : "team.unknown")}
                  </option>
                )}
                {[...(roster?.agents.values() ?? [])].map((agent) => (
                  <option key={agent.id} value={agent.id} disabled={!roster?.available.has(agent.id)}>
                    {roster?.available.has(agent.id)
                      ? agent.name
                      : t("teamSquads.unavailableAgent", { name: agent.name })}
                  </option>
                ))}
              </select>
            </label>
            <label>
              {t("teamSquads.methodologyPreset")}
              {/* trellin-native: Methodology preset selector inside the squad editor dialog without nesting a second floating layer. */}
              <select
                value={draft.methodology_preset_id ?? ""}
                onChange={(event) => update({ methodology_preset_id: event.target.value || undefined })}
                disabled={busy}
              >
                <option value="">{t("teamSquads.noPreset")}</option>
                {presets.map((preset) => (
                  <option key={preset.id} value={preset.id}>
                    {preset.builtin
                      ? t(`teamSquads.builtinPresets.${preset.id}.name`, { defaultValue: preset.name })
                      : preset.name}
                  </option>
                ))}
              </select>
            </label>
            <div className="project-entry-columns">
              <label>
                {t("teamSquads.advancementPolicy")}
                {/* trellin-native: Fixed stage-advancement policy enum inside the squad form with native keyboard type-ahead. */}
                <select
                  value={draft.advancement_policy ?? ""}
                  onChange={(event) =>
                    update({
                      advancement_policy: (event.target.value || undefined) as AdvancementPolicy | undefined,
                    })
                  }
                  disabled={busy}
                >
                  <option value="">{t("teamSquads.advancementPolicies.default")}</option>
                  {ADVANCEMENT_POLICIES.map((policy) => (
                    <option key={policy} value={policy}>
                      {t(`teamSquads.advancementPolicies.${policy}`)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {t("teamSquads.promotionPolicy")}
                {/* trellin-native: Fixed promotion-policy enum with native keyboard type-ahead and label association. */}
                <select
                  value={draft.promotion_policy ?? ""}
                  onChange={(event) =>
                    update({
                      promotion_policy: (event.target.value || undefined) as PromotionPolicy | undefined,
                    })
                  }
                  disabled={busy}
                >
                  <option value="">{t("teamSquads.promotionPolicies.default")}</option>
                  {PROMOTION_POLICIES.map((policy) => (
                    <option key={policy} value={policy}>
                      {t(`teamSquads.promotionPolicies.${policy}`)}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <label>
              {t("teamSquads.guidance.proposer")}
              <textarea
                rows={2}
                value={draft.role_guidance?.proposer ?? ""}
                onChange={(event) => updateGuidance("proposer", event.target.value)}
                disabled={busy}
                placeholder={t("teamSquads.guidance.proposerPlaceholder")}
              />
            </label>
            <label>
              {t("teamSquads.guidance.executor")}
              <textarea
                rows={2}
                value={draft.role_guidance?.executor ?? ""}
                onChange={(event) => updateGuidance("executor", event.target.value)}
                disabled={busy}
                placeholder={t("teamSquads.guidance.executorPlaceholder")}
              />
            </label>
            <label>
              {t("teamSquads.guidance.reviewer")}
              <textarea
                rows={2}
                value={draft.role_guidance?.reviewer ?? ""}
                onChange={(event) => updateGuidance("reviewer", event.target.value)}
                disabled={busy}
                placeholder={t("teamSquads.guidance.reviewerPlaceholder")}
              />
            </label>
          </div>
        </details>
        {template && (
          <details>
            <summary>{t("teamSquads.presetVersion", { version: template.version })}</summary>
            <ol>
              {template.stages.map(({ id }) => (
                <li key={id}>{t(`teamSquads.stages.${id}`)}</li>
              ))}
            </ol>
            <p className="project-entry-note">{t("teamSquads.maxRework", { count: template.max_rework })}</p>
          </details>
        )}
        {!roster && !rosterFailed && <p role="status">{t("common.loading")}</p>}
        {rosterFailed && (
          <div className="project-entry-buttons">
            <p role="alert">{t("teamSquads.errors.roster_unavailable")}</p>
            <Button
              unstyled
              type="button"
              className="button"
              disabled={busy}
              onClick={() => {
                void refreshRoster().then((fresh) => {
                  if (fresh && failure === "roster_unavailable") setFailure(undefined);
                });
              }}
            >
              {t("teamAgents.retry")}
            </Button>
          </div>
        )}
        {notice && !(rosterFailed && notice === "roster_unavailable") && (
          <p role="alert" id={errorId} className="project-entry-status">
            {t(`teamSquads.errors.${notice}`, { defaultValue: t("teamSquads.errors.save_failed") })}
          </p>
        )}
        {conflict && (
          <div className="project-entry-buttons">
            <Button unstyled type="button" className="button" disabled={busy} onClick={() => void reload()}>
              {t("teamSquads.loadLatest")}
            </Button>
            {reloadFailed && <p role="alert">{t("teamSquads.reloadFailed")}</p>}
          </div>
        )}
        <footer className="team-agent-footer">
          <span className="team-agent-footer-spacer" />
          <Button unstyled className="button" type="button" disabled={busy} onClick={() => dialog.current?.close()}>
            {t("common.cancel")}
          </Button>
          <Button unstyled className="button primary" type="submit" disabled={busy || conflict || !roster || !template}>
            {t(submitting.current ? "teamSquads.saving" : "teamSquads.save")}
          </Button>
        </footer>
      </form>
    </dialog>
  );
}

function MethodologyPresetEditor({
  session,
  initial,
  onSaved,
  onClose,
}: {
  session: string;
  initial: MethodologyPresetDraft;
  onSaved: (preset: MethodologyPreset) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const title = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const [draft, setDraft] = useState(initial);
  const [failure, setFailure] = useState<string>();
  const save = useSaveMethodologyPreset(session);

  useLayoutEffect(() => {
    if (dialog.current && !dialog.current.open) dialog.current.showModal();
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (save.isPending) return;
    const name = draft.name.trim();
    if (!name || [...name].length > 80) {
      setFailure("preset_invalid");
      return;
    }
    if (!draft.proposer_rules.trim() && !draft.executor_rules.trim() && !draft.reviewer_rules.trim()) {
      setFailure("preset_rules_required");
      return;
    }
    setFailure(undefined);
    try {
      const { preset } = await save.mutateAsync({ ...draft, name });
      onSaved(preset);
      dialog.current?.close();
    } catch (error) {
      setFailure(saveError(error));
    }
  }

  return (
    <dialog
      ref={dialog}
      className="project-entry"
      aria-labelledby={title}
      onClose={onClose}
      onCancel={(event) => {
        if (save.isPending) event.preventDefault();
      }}
    >
      <header className="project-entry-head">
        <h2 id={title}>{t(initial.revision ? "teamSquads.presets.edit" : "teamSquads.presets.add")}</h2>
      </header>
      <form className="project-entry-body project-entry-form" onSubmit={(event) => void submit(event)} noValidate>
        <label>
          {t("teamSquads.presets.name")}
          <input
            value={draft.name}
            onChange={(event) => setDraft({ ...draft, name: event.target.value })}
            required
            disabled={save.isPending}
          />
        </label>
        <label>
          {t("teamSquads.presets.summary")}
          <input
            value={draft.summary}
            onChange={(event) => setDraft({ ...draft, summary: event.target.value })}
            disabled={save.isPending}
          />
        </label>
        <label>
          {t("teamSquads.presets.proposerRules")}
          <textarea
            rows={2}
            value={draft.proposer_rules}
            onChange={(event) => setDraft({ ...draft, proposer_rules: event.target.value })}
            disabled={save.isPending}
          />
        </label>
        <label>
          {t("teamSquads.presets.executorRules")}
          <textarea
            rows={3}
            value={draft.executor_rules}
            onChange={(event) => setDraft({ ...draft, executor_rules: event.target.value })}
            disabled={save.isPending}
          />
        </label>
        <label>
          {t("teamSquads.presets.reviewerRules")}
          <textarea
            rows={3}
            value={draft.reviewer_rules}
            onChange={(event) => setDraft({ ...draft, reviewer_rules: event.target.value })}
            disabled={save.isPending}
          />
        </label>
        {failure && (
          <p role="alert" className="project-entry-status">
            {t(`teamSquads.errors.${failure}`, { defaultValue: t("teamSquads.errors.save_failed") })}
          </p>
        )}
        <footer className="team-agent-footer">
          <span className="team-agent-footer-spacer" />
          <Button
            unstyled
            className="button"
            type="button"
            disabled={save.isPending}
            onClick={() => dialog.current?.close()}
          >
            {t("common.cancel")}
          </Button>
          <Button unstyled className="button primary" type="submit" disabled={save.isPending}>
            {t(save.isPending ? "teamSquads.saving" : "teamSquads.presets.save")}
          </Button>
        </footer>
      </form>
    </dialog>
  );
}
