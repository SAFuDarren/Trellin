import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import { ApiError } from "../api/client";
import {
  approveSquadRun,
  saveProjectSourceMode,
  sourceModeKey,
  sourceWorkspaceKey,
  useProjectSourceMode,
  type SourceMode,
  type SourceModePreference,
  previewSquadRun,
  type InputPin,
  type PremiseGoal,
  type ResearchDirection,
  type SourceDirectory,
  type SquadRun,
  type SquadRunPreview,
  type SquadRunRequest,
} from "../api/squadRuns";
import { SQUAD_ROLES, useTeamSquads } from "../api/teamSquads";
import { destinationHref } from "../shell/spaces";
import { TechnicalDetails } from "./TechnicalDetails";
import { Button } from "../ui/Button";

export function squadRunError(t: TFunction, error: unknown, fallback: string) {
  const code = error instanceof ApiError ? (error.code ?? error.message) : typeof error === "string" ? error : "";
  const fallbackText = t(`squadRun.errors.${fallback}`);
  if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
    return t("squadRun.errors.identity");
  }
  if (code.startsWith("team_squads.")) return t(`teamSquads.errors.${code.slice(12)}`, { defaultValue: fallbackText });
  if (code.startsWith("connection.")) return t(`errors.${code}`, { defaultValue: fallbackText });
  return t(`squadRun.errors.${code.split(".").at(-1)}`, { defaultValue: fallbackText });
}

export function OfferDirection({ direction }: { direction: ResearchDirection }) {
  const { t } = useTranslation();
  return (
    <div className="squad-stack">
      <dl className="squad-facts">
        <dt>{t("squadRun.question")}</dt>
        <dd>{direction.question}</dd>
        <dt>{t("squadRun.deliverable")}</dt>
        <dd>{direction.deliverable}</dd>
        <dt>{t("squadRun.criteria")}</dt>
        <dd>{direction.acceptance_criteria}</dd>
        <dt>{t("squadRun.capabilities")}</dt>
        <dd>
          {direction.required_capabilities.length ? direction.required_capabilities.join(", ") : t("squadRun.none")}
        </dd>
      </dl>
      {(direction.claim_id || direction.proof_note) && (
        <TechnicalDetails>
          <dl className="squad-facts">
            {direction.claim_id && (
              <>
                <dt>{t("team.claim")}</dt>
                <dd className="mono">{direction.claim_id}</dd>
              </>
            )}
            {direction.proof_note && (
              <>
                <dt>{t("squadRun.proofNote")}</dt>
                <dd className="mono">
                  {direction.proof_note.node_id} · {direction.proof_note.draft_revision}
                </dd>
              </>
            )}
          </dl>
        </TechnicalDetails>
      )}
    </div>
  );
}

export function InputPins({ pins }: { pins: InputPin[] }) {
  const { t } = useTranslation();
  return (
    <div className="squad-pins">
      <h4>{t("squadRun.inputs")}</h4>
      {pins.length ? (
        <>
          <p>{t("squadRun.inputCount", { count: pins.length })}</p>
          <TechnicalDetails>
            <ul>
              {pins.map((pin) => (
                <li key={pin.reference_id}>
                  <dl className="squad-facts">
                    <dt>{t("squadRun.reference")}</dt>
                    <dd className="mono">{pin.reference_id}</dd>
                    <dt>{t("squadRun.source")}</dt>
                    <dd className="mono">{pin.source_id}</dd>
                    <dt>{t("squadRun.digest")}</dt>
                    <dd className="mono">{pin.sha256}</dd>
                  </dl>
                </li>
              ))}
            </ul>
          </TechnicalDetails>
        </>
      ) : (
        <p>{t("squadRun.noInputs")}</p>
      )}
    </div>
  );
}

export function DirectoryFact({ directory }: { directory?: SourceDirectory }) {
  const { t } = useTranslation();
  if (!directory) return null;
  return (
    <>
      <dt>{t("squadRun.directory")}</dt>
      <dd>{t(`squadRun.directoryKinds.${directory.kind}`)}</dd>
    </>
  );
}

function PreviewScope({ preview }: { preview: SquadRunPreview }) {
  const { t } = useTranslation();
  const snapshot = preview.outgoing.source_snapshot;
  return (
    <div className="squad-stack">
      <header>
        <h4>{preview.plan.squad.name}</h4>
        <p>{t("squadRun.runLimits", { calls: preview.max_calls, rework: preview.max_rework })}</p>
        <p>{t("squadRun.projectBudget")}</p>
      </header>
      {preview.plan.source_directory && (
        <dl className="squad-facts">
          <DirectoryFact directory={preview.plan.source_directory} />
        </dl>
      )}
      {preview.plan.workflow && (
        <dl className="squad-facts">
          {preview.plan.workflow.proposer && (
            <>
              <dt>{t("teamSquads.roles.proposer")}</dt>
              <dd>{preview.plan.workflow.proposer.name}</dd>
            </>
          )}
          {preview.plan.workflow.methodology_preset && (
            <>
              <dt>{t("teamSquads.methodologyPreset")}</dt>
              <dd>
                {preview.plan.workflow.methodology_preset.builtin
                  ? t(`teamSquads.builtinPresets.${preview.plan.workflow.methodology_preset.id}.name`, {
                      defaultValue: preview.plan.workflow.methodology_preset.name,
                    })
                  : preview.plan.workflow.methodology_preset.name}
              </dd>
            </>
          )}
          {preview.plan.workflow.advancement_policy && (
            <>
              <dt>{t("teamSquads.advancementPolicy")}</dt>
              <dd>{t(`teamSquads.advancementPolicies.${preview.plan.workflow.advancement_policy}`)}</dd>
            </>
          )}
          {preview.plan.workflow.promotion_policy && (
            <>
              <dt>{t("teamSquads.promotionPolicy")}</dt>
              <dd>{t(`teamSquads.promotionPolicies.${preview.plan.workflow.promotion_policy}`)}</dd>
            </>
          )}
        </dl>
      )}
      <div className="squad-roles">
        {SQUAD_ROLES.map((role) => {
          const scope = preview.scopes[role];
          return (
            <section key={role}>
              <h4>
                {t(`teamSquads.roles.${role}`)} · {scope.agent_name}
              </h4>
              <p>
                {scope.connection.model} ·{" "}
                {t(
                  `team.providers.${scope.connection.provider === "ollama-native" ? "ollama" : scope.connection.provider}`,
                  {
                    defaultValue: scope.connection.provider,
                  },
                )}
              </p>
              <p>{t(scope.external ? "squadRun.externalRole" : "squadRun.localRole")}</p>
              <p>
                {t("squadRun.callLimits", {
                  seconds: scope.limits.wall_seconds,
                  tokens: scope.limits.max_output_tokens,
                })}
              </p>
              <details>
                <summary>{t("squadRun.roleScope")}</summary>
                <dl className="squad-facts">
                  <dt>{t("squadRun.agentRevision")}</dt>
                  <dd>{scope.agent_revision}</dd>
                  <dt>{t("squadRun.connectionDigest")}</dt>
                  <dd className="mono">{scope.connection.fingerprint}</dd>
                  <dt>{t("squadRun.tools")}</dt>
                  <dd>{scope.tools.join(", ")}</dd>
                  <dt>{t("teamAgents.instructions")}</dt>
                  <dd>{preview.outgoing.role_instructions[role] || t("teamAgents.instructionsEmpty")}</dd>
                </dl>
              </details>
            </section>
          );
        })}
      </div>
      <OfferDirection direction={preview.outgoing.direction} />
      {preview.outgoing.goal_statement && (
        <dl className="squad-facts">
          <dt>{t("squadRun.goalWording")}</dt>
          <dd>{preview.outgoing.goal_statement.wording}</dd>
          <dt>{t("squadRun.goalLean")}</dt>
          <dd>
            <pre className="code-block">{preview.outgoing.goal_statement.lean}</pre>
          </dd>
        </dl>
      )}
      <InputPins pins={preview.outgoing.input_pins} />
      {snapshot && (
        <section>
          <h4>{t("squadRun.snapshot")}</h4>
          <p>{t("squadRun.snapshotSize", { files: snapshot.file_count, bytes: snapshot.byte_count })}</p>
          <TechnicalDetails>
            <dl className="squad-facts">
              <dt>{t("squadRun.digest")}</dt>
              <dd className="mono">{snapshot.sha256}</dd>
            </dl>
          </TechnicalDetails>
        </section>
      )}
      {preview.outgoing.prior_run_deliveries && <p>{t("squadRun.handoffScope")}</p>}
    </div>
  );
}

export function SquadRunApproval({
  session,
  workspace,
  offer,
  hasInputs,
  goal,
  onApproved,
}: {
  session: string;
  workspace: string;
  offer: string;
  hasInputs: boolean;
  goal?: PremiseGoal;
  onApproved: (run: SquadRun) => void;
}) {
  const { t } = useTranslation();
  const squads = useTeamSquads(session);
  const heading = useId();
  const [request, setRequest] = useState<SquadRunRequest>();
  const [preview, setPreview] = useState<SquadRunPreview>();
  const [confirmed, setConfirmed] = useState(false);
  const [pending, setPending] = useState<"preview" | "approve">();
  const [failure, setFailure] = useState<{ stage: "preview" | "approve"; error: unknown }>();
  const [uncertain, setUncertain] = useState(false);
  const busy = useRef(false);

  const patch = request?.output === "patch";
  const premise = request?.output === "scope_premise_v1";
  const staleGoal =
    premise &&
    (!goal ||
      (preview &&
        (preview.plan.scope_target?.claim_id !== goal.claim_id ||
          preview.plan.scope_target.frame_sha256 !== goal.frame_sha256 ||
          preview.outgoing.goal_statement?.wording !== goal.wording ||
          preview.outgoing.goal_statement?.lean !== goal.lean)));
  const preference = useProjectSourceMode(session, workspace, patch);
  const current = preference.isSuccess && !preference.isFetching ? preference.data : undefined;
  const mode = request?.source_mode ?? (current !== undefined ? (current?.source_mode ?? "isolated") : undefined);
  const queries = useQueryClient();
  const saveMode = useMutation({
    mutationFn: (choice: { source_mode: SourceMode; source_revision: string }) =>
      saveProjectSourceMode(session, choice),
    onSuccess: (saved) => {
      const key = sourceModeKey(session, workspace);
      if (queries.getQueryData<SourceModePreference | null>(key)?.source_revision === saved.source_revision)
        queries.setQueryData(key, saved);
      else void queries.invalidateQueries({ queryKey: key });
      void queries.invalidateQueries({ queryKey: sourceWorkspaceKey(session, workspace) });
    },
    onError: () => {
      void preference.refetch();
    },
    retry: false,
  });

  const saveUnconfirmed =
    saveMode.isError &&
    (current?.source_revision !== saveMode.variables.source_revision ||
      current?.source_mode !== saveMode.variables.source_mode);

  async function prepare() {
    if (!request || busy.current || (premise && !goal) || (patch && !mode)) return;
    busy.current = true;
    setPending("preview");
    setConfirmed(false);
    setPreview(undefined);
    setFailure(undefined);
    try {
      const draft: SquadRunRequest = patch ? { ...request, output: "patch", source_mode: mode } : request;
      setPreview(await previewSquadRun(session, draft, workspace, patch ? current?.source_revision : undefined, goal));
      setRequest(draft);
    } catch (error) {
      setFailure({ stage: "preview", error });
      if (patch && error instanceof ApiError && error.status === 409) void preference.refetch();
    } finally {
      busy.current = false;
      setPending(undefined);
    }
  }

  async function authorize() {
    if (!request || !preview || busy.current || (staleGoal && !uncertain) || (preview.external && !confirmed)) return;
    busy.current = true;
    setPending("approve");
    setFailure(undefined);
    try {
      onApproved(
        await approveSquadRun(
          session,
          { ...request, token: preview.token, confirm_external: preview.external },
          preview.plan.id,
        ),
      );
    } catch (error) {
      const ambiguous = error instanceof ApiError && error.message === "squadRun.approval_unknown";
      setUncertain(ambiguous);
      setFailure({ stage: "approve", error });
      if (!ambiguous) {
        setConfirmed(false);
        setPreview(undefined);
      }
    } finally {
      busy.current = false;
      setPending(undefined);
    }
  }

  function changeRequest(squad: string, output?: SquadRunRequest["output"], choice?: SourceMode) {
    saveMode.reset();
    const identity = { run_id: crypto.randomUUID(), offer_id: offer, squad_id: squad };
    const selected: SquadRunRequest =
      output === "patch" ? { ...identity, output, source_mode: choice } : { ...identity, output };
    setRequest(squad ? selected : undefined);
    setPreview(undefined);
    setConfirmed(false);
    setFailure(undefined);
  }

  const saved = squads.data?.squads ?? [];
  return (
    <section className="agent-work-section squad-stack" aria-labelledby={heading}>
      <h3 id={heading}>{t("squadRun.assign")}</h3>
      {squads.isPending ? (
        <p role="status">{t("common.loading")}</p>
      ) : squads.isError ? (
        <div className="project-entry-buttons">
          <p role="alert">{t("teamSquads.listFailed")}</p>
          <Button unstyled type="button" className="button" onClick={() => void squads.refetch()}>
            {t("teamAgents.retry")}
          </Button>
        </div>
      ) : !saved.length ? (
        <p>
          {t("teamSquads.empty")} <a href={destinationHref("team", "squads")}>{t("squadRun.configure")}</a>
        </p>
      ) : (
        <>
          <div className="project-entry-form">
            <label>
              {t("squadRun.squad")}
              {/* trellin-native: Compact squad selector with native keyboard type-ahead inside the run approval panel. */}
              <select
                value={request?.squad_id ?? ""}
                disabled={Boolean(pending) || uncertain}
                onChange={({ target }) => {
                  changeRequest(target.value);
                }}
              >
                <option value="">{t("squadRun.choose")}</option>
                {saved.map((squad) => (
                  <option key={squad.id} value={squad.id}>
                    {squad.name}
                  </option>
                ))}
              </select>
            </label>
            {(hasInputs || goal || premise) && request && (
              <label>
                {t("squadRun.output")}
                {/* trellin-native: Fixed output-mode enum with native keyboard selection and label association. */}
                <select
                  value={request.output ?? "text"}
                  disabled={Boolean(pending) || uncertain || saveMode.isPending}
                  onChange={({ target }) =>
                    changeRequest(
                      request.squad_id,
                      target.value === "patch" || target.value === "scope_premise_v1" ? target.value : undefined,
                    )
                  }
                >
                  <option value="text">{t("squadRun.outputs.text")}</option>
                  {hasInputs && <option value="patch">{t("squadRun.outputs.patch")}</option>}
                  {(goal || premise) && (
                    <option disabled={!goal} value="scope_premise_v1">
                      {t("squadRun.outputs.premise")}
                    </option>
                  )}
                </select>
              </label>
            )}
            {patch && request && (
              <label>
                {t("squadRun.directory")}
                {/* trellin-native: Fixed workspace-directory enum with native keyboard selection and label association. */}
                <select
                  value={mode ?? ""}
                  disabled={Boolean(pending) || uncertain || saveMode.isPending}
                  onChange={({ target }) => {
                    if (target.value === "direct" || target.value === "isolated")
                      changeRequest(request.squad_id, "patch", target.value);
                  }}
                >
                  {!mode && <option value="">{t("squadRun.chooseDirectory")}</option>}
                  <option value="isolated">{t("squadRun.outputs.isolated")}</option>
                  <option value="direct">{t("squadRun.outputs.direct")}</option>
                </select>
              </label>
            )}
          </div>
          {premise && goal && <p>{t("squadRun.premiseGoal", { goal: goal.wording })}</p>}
          {staleGoal && <p role="status">{t("squadRun.premiseChanged")}</p>}
          {patch && current && mode && (
            <div className="project-entry-buttons">
              {current.source_mode === mode ? (
                <span role="status">{t("squadRun.preferredDirectory")}</span>
              ) : (
                <Button
                  unstyled
                  type="button"
                  className="button"
                  disabled={saveMode.isPending || Boolean(pending) || uncertain}
                  onClick={() => saveMode.mutate({ source_revision: current.source_revision, source_mode: mode })}
                >
                  {t("squadRun.saveDirectory")}
                </Button>
              )}
            </div>
          )}
          {patch && (preference.isError || saveUnconfirmed) && (
            <div className="project-entry-buttons">
              <p role="alert">
                {t(saveUnconfirmed ? "squadRun.preferenceSaveFailed" : "squadRun.preferenceReadFailed")}
              </p>
              {preference.isError && (
                <Button unstyled type="button" className="button" onClick={() => void preference.refetch()}>
                  {t("teamAgents.retry")}
                </Button>
              )}
            </div>
          )}
          {patch && mode === "direct" && <p>{t("squadRun.directHint")}</p>}
          {!uncertain && (
            <div className="project-entry-buttons">
              <Button
                unstyled
                type="button"
                className="button"
                disabled={!request || Boolean(pending) || (premise && !goal) || (patch && !mode)}
                onClick={() => void prepare()}
              >
                {t("squadRun.preview")}
              </Button>
            </div>
          )}
        </>
      )}
      {pending && <p role="status">{t(pending === "preview" ? "squadRun.preparing" : "squadRun.authorizing")}</p>}
      {failure && (
        <p className="project-entry-status" role="alert">
          {squadRunError(t, failure.error, failure.stage === "preview" ? "preview_failed" : "approve_failed")}
        </p>
      )}
      {preview && (
        <section aria-label={t("squadRun.preview")} className="squad-stack squad-preview">
          <PreviewScope preview={preview} />
          {preview.external && (
            <label className="squad-confirm">
              <input
                type="checkbox"
                checked={confirmed}
                disabled={Boolean(pending) || uncertain}
                onChange={({ target }) => setConfirmed(target.checked)}
              />
              {t("squadRun.confirmExternal")}
            </label>
          )}
          <div className="project-entry-buttons">
            <Button
              unstyled
              type="button"
              className="button primary"
              disabled={Boolean(pending) || Boolean(staleGoal && !uncertain) || (preview.external && !confirmed)}
              onClick={() => void authorize()}
            >
              {t(uncertain ? "squadRun.retryApproval" : "squadRun.approve")}
            </Button>
          </div>
        </section>
      )}
    </section>
  );
}
