import { useId, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import { dispatchableConnection } from "../api/modelConnections";
import { useTeamAgents, type TeamAgent } from "../api/teamAgents";
import {
  EXECUTE_AND_REVIEW,
  SQUAD_ROLES,
  useSaveSquad,
  useSquadConnections,
  useTeamSquads,
  type Squad,
  type SquadConnection,
  type SquadTemplate,
} from "../api/teamSquads";
import { href } from "../shell/route";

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
  const [editing, setEditing] = useState<Squad | null>(null);
  const [notice, setNotice] = useState("");
  const returnFocus = useRef<HTMLButtonElement>(null);
  const supported = snapshot.data?.templates.find(({ id, version }) => id === EXECUTE_AND_REVIEW && version === 1);
  const squads = [...(snapshot.data?.squads ?? [])].sort((a, b) => a.name.localeCompare(b.name, i18n.language));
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

  function agentName(id: string) {
    return (
      profiles.data?.agents.find((agent) => agent.id === id)?.name ??
      t(profiles.isSuccess ? "teamSquads.missingAgent" : "team.unknown")
    );
  }

  return (
    <div className="page-body team-body">
      <div className="team-heading">
        <button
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
        </button>
      </div>
      {notice && <p role="status">{t("teamSquads.saved", { name: notice })}</p>}
      {snapshot.isPending && <p role="status">{t("common.loading")}</p>}
      {snapshot.isError && (
        <div className="project-entry-buttons">
          <p role="alert">
            {t(unauthorized(snapshot.error) ? "teamSquads.errors.not_authorized" : "teamSquads.listFailed")}
          </p>
          <button type="button" className="button" onClick={() => void snapshot.refetch()}>
            {t("teamAgents.retry")}
          </button>
        </div>
      )}
      {snapshot.isSuccess && !supported && <p role="alert">{t("teamSquads.errors.template_unavailable")}</p>}
      {roster && roster.available.size < 2 && (
        <p className="inline-note">
          {t("teamSquads.needTwoAgents")} <a href={href("team", "agents")}>{t("team.pages.agents")}</a>
          {" · "}
          <a href={href("team", "models")}>{t("team.pages.models")}</a>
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
              {squads.map((squad) => (
                <tr key={squad.id}>
                  <th scope="row">
                    {squad.name}
                    <span className="team-secondary">
                      {t(squad.template_id === EXECUTE_AND_REVIEW ? "teamSquads.preset" : "team.unknown")}
                    </span>
                  </th>
                  <td>{agentName(squad.executor_id)}</td>
                  <td>{agentName(squad.reviewer_id)}</td>
                  <td>
                    <button
                      type="button"
                      className="button"
                      aria-label={t("teamSquads.editNamed", { name: squad.name })}
                      onClick={(event) => openEditor(squad, event.currentTarget)}
                    >
                      {t("teamAgents.edit")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {editing && (
        <SquadEditor
          session={session}
          initial={editing}
          template={template}
          roster={roster}
          rosterFailed={rosterFailed}
          refreshRoster={refreshRoster}
          readLatest={async () => {
            const result = await snapshot.refetch();
            return result.isSuccess ? result.data.squads.find(({ id }) => id === editing.id) : undefined;
          }}
          onSaved={(squad) => setNotice(squad.name)}
          onClose={() => {
            setEditing(null);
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
      const { squad } = await save.mutateAsync({ ...draft, name });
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
            <button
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
            </button>
          </div>
        )}
        {notice && !(rosterFailed && notice === "roster_unavailable") && (
          <p role="alert" id={errorId} className="project-entry-status">
            {t(`teamSquads.errors.${notice}`, { defaultValue: t("teamSquads.errors.save_failed") })}
          </p>
        )}
        {conflict && (
          <div className="project-entry-buttons">
            <button type="button" className="button" disabled={busy} onClick={() => void reload()}>
              {t("teamSquads.loadLatest")}
            </button>
            {reloadFailed && <p role="alert">{t("teamSquads.reloadFailed")}</p>}
          </div>
        )}
        <footer className="team-agent-footer">
          <span className="team-agent-footer-spacer" />
          <button className="button" type="button" disabled={busy} onClick={() => dialog.current?.close()}>
            {t("common.cancel")}
          </button>
          <button className="button primary" type="submit" disabled={busy || conflict || !roster || !template}>
            {t(submitting.current ? "teamSquads.saving" : "teamSquads.save")}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
