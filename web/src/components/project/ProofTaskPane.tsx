import { Button } from "../../ui/Button";
import { useState, type FormEvent } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { api } from "../../api/client";
import {
  connectionChoiceLabel,
  connectionModelLabel,
  dispatchableConnection,
  useModelConnections,
  type ModelConnection,
} from "../../api/modelConnections";
import {
  useProofTask,
  type ProofTask,
  type PublicModel,
  type RecordedModelUsage,
  type RecordedUsageTotals,
} from "../../api/proofTask";
import { Picker } from "../FloatingControls";
import { destinationHref } from "../../shell/spaces";
import { looksLikeLeanDiagnostic } from "../../workbench/leanErrors";
import { formatLeanStatement } from "../../workbench/leanStatement";
import { LeanErrorBanner } from "../LeanErrorBanner";
import { LeanStatementBlock } from "../LeanStatementBlock";
import { LoadError, LoadingRegion, PlaceholderBar } from "../../ui/LoadingState";

type AvailableConnection = ModelConnection & PublicModel;
type StartDetails = {
  token: string;
  model_rounds: number;
  route_parallelism?: number;
  route_stall_limit?: number;
  reason: string;
  public_model?: Pick<PublicModel, "id" | "fingerprint">;
  confirm_external?: true;
};
type Action =
  | { kind: "start"; details: StartDetails }
  | { kind: "stop"; details: { policy_id: string; reason: string } };

function LeanStatement({ text }: { text: string }) {
  const { t } = useTranslation();
  const formatted = formatLeanStatement(text);
  const code = <LeanStatementBlock text={text} />;
  return formatted.length > 240 || formatted.split("\n").length > 5 ? (
    <details>
      <summary>{t("proofTask.showLean")}</summary>
      {code}
    </details>
  ) : (
    code
  );
}

function RecordedUsageSummary({ usage }: { usage: RecordedModelUsage }) {
  const { t } = useTranslation();

  function formatTotals(totals: RecordedUsageTotals) {
    const calls = t("proofTask.recordedUsage.calls", { count: totals.recorded_attempts });
    const cost = totals.cost_usd;
    if (cost.reported_total !== null && cost.reported_attempts > 0) {
      const costText =
        cost.unknown_attempts > 0
          ? t("proofTask.recordedUsage.partialCost", {
              cost: cost.reported_total,
              reported: cost.reported_attempts,
              total: totals.recorded_attempts,
            })
          : t("proofTask.recordedUsage.cost", { cost: cost.reported_total });
      return `${calls} · ${costText}`;
    }
    return `${calls} · ${t("proofTask.recordedUsage.callsOnly")}`;
  }

  function roleLabel(role: string) {
    if (role === "proving") return t("roleModels.roles.proving.label");
    if (role === "plan" || role === "planning" || role === "explore") return t("roleModels.roles.planning.label");
    if (role === "audit" || role === "check" || role === "checking") return t("roleModels.roles.checking.label");
    return role;
  }

  const rows: { key: string; label: string; totals: RecordedUsageTotals }[] = [];
  if (usage.proving.recorded_attempts > 0) {
    rows.push({ key: "proving", label: roleLabel("proving"), totals: usage.proving });
  }
  for (const [role, totals] of Object.entries(usage.other_roles)) {
    if (totals.recorded_attempts > 0) {
      rows.push({ key: role, label: roleLabel(role), totals });
    }
  }

  return (
    <section className="recorded-model-usage" aria-labelledby="recorded-model-usage-heading">
      <h4 id="recorded-model-usage-heading">{t("proofTask.recordedUsage.title")}</h4>
      <p className="project-entry-note">{t("proofTask.recordedUsage.total", { summary: formatTotals(usage.total) })}</p>
      {rows.length > 0 && (
        <ul>
          {rows.map(({ key, label, totals }) => (
            <li key={key}>
              {label} · {formatTotals(totals)}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function StartTaskForm({
  token,
  policy,
  localModelAllowed,
  externalModelAllowed,
  connections,
  requiresExternal,
  pending,
  onStart,
}: {
  token: string;
  policy: ProofTask["policy"];
  localModelAllowed: boolean;
  externalModelAllowed: boolean;
  connections: AvailableConnection[];
  requiresExternal: boolean;
  pending: boolean;
  onStart: (details: StartDetails) => void;
}) {
  const { t } = useTranslation();
  const [rounds, setRounds] = useState(policy?.model_rounds ?? 0);
  const [width, setWidth] = useState(policy?.route_parallelism ?? 1);
  const [stallLimit, setStallLimit] = useState(policy?.route_stall_limit ?? 3);
  const [approvedScope, setApprovedScope] = useState<string | null>(null);
  const [connectionId, setConnectionId] = useState("");
  const chosenConnection = connections.find(({ id }) => id === connectionId);
  const selected = policy?.public_model ?? chosenConnection;
  const model = selected && `${t(`team.providers.${selected.provider}`)} · ${connectionModelLabel(t, selected)}`;
  const blockedSelection = Boolean((requiresExternal || connectionId) && !selected);
  const authorization = JSON.stringify([token, rounds, width, stallLimit, selected?.id, selected?.fingerprint]);
  const approved = approvedScope === authorization;

  function start(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!approved || pending || blockedSelection) return;
    const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
    if (!reason) return;
    setApprovedScope(null);
    onStart({
      token,
      model_rounds: rounds,
      reason,
      ...(width > 1 && { route_parallelism: width, route_stall_limit: stallLimit }),
      ...(selected && { public_model: { id: selected.id, fingerprint: selected.fingerprint }, confirm_external: true }),
    });
  }
  return (
    <form className="project-entry-form" onSubmit={start}>
      {externalModelAllowed && !policy && (
        <div className="project-entry-field">
          <label htmlFor="proof-task-model-picker">{t("proofTask.modelConnection")}</label>
          <Picker
            label={t("proofTask.modelConnection")}
            triggerId="proof-task-model-picker"
            triggerClassName="project-entry-picker"
            trigger={
              chosenConnection
                ? connectionChoiceLabel(t, chosenConnection)
                : t(requiresExternal ? "proofTask.modelConnection" : "proofTask.noExternal")
            }
            value={connectionId}
            disabled={pending}
            searchLabel={t("conversations.searchModels")}
            emptyLabel={t("picker.noMatches")}
            groups={[
              {
                options: [
                  { id: "", label: t(requiresExternal ? "proofTask.modelConnection" : "proofTask.noExternal") },
                  ...connections.map((connection) => ({
                    id: connection.id,
                    label: connectionChoiceLabel(t, connection),
                  })),
                ],
              },
            ]}
            onSelect={(id) => {
              if (id === connectionId) return;
              setConnectionId(id);
              setRounds(id ? 1 : 0);
              setWidth(1);
              setStallLimit(3);
              setApprovedScope(null);
            }}
          />
          {!connections.length && <a href={destinationHref("team", "models")}>{t("proofTask.connectModel")}</a>}
        </div>
      )}
      {(localModelAllowed || selected) && !policy && (
        <label>
          {t(selected ? "proofTask.externalRounds" : "proofTask.modelRounds")}
          {/* trellin-native: Small fixed round-limit enum inside the proof task form with native keyboard navigation. */}
          <select
            value={rounds}
            disabled={pending}
            onChange={(event) => {
              const next = Number(event.target.value);
              setRounds(next);
              if (next < width) {
                setWidth(1);
                setStallLimit(3);
              }
              setApprovedScope(null);
            }}
          >
            {(selected ? [1, 2, 3, 4, 5, 6, 7, 8] : [0, 1, 2, 3, 4, 5, 6, 7, 8]).map((count) => (
              <option key={count} value={count}>
                {count}
              </option>
            ))}
          </select>
        </label>
      )}
      {localModelAllowed && !selected && !requiresExternal && !policy && rounds >= 2 && (
        <label>
          {t("proofTask.routeParallelism")}
          {/* trellin-native: Small fixed route-parallelism enum inside the proof task form with native keyboard navigation. */}
          <select
            value={width}
            disabled={pending}
            onChange={(event) => {
              const next = Number(event.target.value);
              setWidth(next);
              if (next === 1) setStallLimit(3);
              setApprovedScope(null);
            }}
          >
            {[1, 2, 3]
              .filter((value) => value <= rounds)
              .map((value) => (
                <option key={value} value={value}>
                  {value}
                </option>
              ))}
          </select>
        </label>
      )}
      {width > 1 && !policy && (
        <label>
          {t("proofTask.routeStallLimit")}
          {/* trellin-native: Small fixed stall-limit enum inside the proof task form with native keyboard navigation. */}
          <select
            value={stallLimit}
            disabled={pending}
            onChange={(event) => {
              setStallLimit(Number(event.target.value));
              setApprovedScope(null);
            }}
          >
            {[1, 2, 3].map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
      )}
      {!selected && !requiresExternal && (
        <p className="project-entry-note">
          {t(rounds ? "proofTask.localAllowance" : "proofTask.programOnly", { count: rounds })}
        </p>
      )}
      <label>
        {t("review.reason")}
        <input name="reason" maxLength={500} required />
      </label>
      <label className="project-entry-check">
        <input
          type="checkbox"
          checked={approved}
          disabled={pending || blockedSelection}
          required
          onChange={(event) => setApprovedScope(event.target.checked ? authorization : null)}
        />
        {t(model ? "proofTask.externalAuthorize" : "proofTask.authorize", { model, count: rounds })}
      </label>
      <div className="project-entry-buttons">
        <Button unstyled className="button primary" type="submit" disabled={pending || !approved || blockedSelection}>
          {t(pending ? "common.loading" : policy ? "proofTask.resume" : "proofTask.start")}
        </Button>
      </div>
    </form>
  );
}

export function ProofTaskPane({ session, claimId }: { session: string; claimId: string }) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const task = useProofTask(session, claimId);
  const choosingConnection =
    task.data?.external_model_allowed === true &&
    task.data.can_start &&
    (task.data.state === "stopped" || !task.data.policy);
  const connections = useModelConnections(session, choosingConnection);
  const action = useMutation({
    mutationFn: ({ kind, details }: Action) =>
      api<{ policy_id: string }>(session, "/api/proof-task/" + kind, { data: { claim_id: claimId, ...details } }),
    onSettled: () =>
      Promise.all(
        [["proof-task", session, claimId], ["progress"], ["graph", claimId], ["activity", claimId], ["inbox"]].map(
          (queryKey) => queries.invalidateQueries({ queryKey }),
        ),
      ),
  });
  if (task.isError) {
    return (
      <LoadError
        fill
        className="proof-task-error"
        message={t(`errors.${task.error.message}`, { defaultValue: t("proofTask.loadFailed") })}
        onRetry={() => void task.refetch()}
        retrying={task.isFetching}
      />
    );
  }
  if (!task.data) {
    return (
      <LoadingRegion className="proof-task-placeholder" label={t("common.loading")}>
        <PlaceholderBar variant="title" width="68%" />
        <PlaceholderBar variant="block" width="100%" height="36px" />
        <div className="inspector-placeholder-block" aria-hidden="true">
          <PlaceholderBar width="96px" />
          <PlaceholderBar variant="code" width="100%" />
        </div>
        <div className="inspector-placeholder-block" aria-hidden="true">
          <PlaceholderBar width="78%" />
          <PlaceholderBar variant="field" width="100%" />
        </div>
        <div className="inspector-placeholder-row" aria-hidden="true">
          <PlaceholderBar width="16px" height="16px" />
          <PlaceholderBar width="72%" />
        </div>
        <div className="proof-task-placeholder-actions" aria-hidden="true">
          <PlaceholderBar variant="button" width="128px" />
        </div>
      </LoadingRegion>
    );
  }
  const {
    state,
    title,
    scope,
    receipt,
    decisions,
    blocker,
    policy,
    phase,
    obligations,
    adopted,
    recorded_model_usage: recordedModelUsage,
  } = task.data;
  const model = policy?.public_model;
  const usage = policy?.model_usage?.filter(
    ({ input_tokens, output_tokens, cost_usd }) => input_tokens != null || output_tokens != null || cost_usd != null,
  );
  const counterexample = receipt?.kind === "counterexample";
  const stateKey = adopted
    ? counterexample
      ? "proofTask.refutationAdopted"
      : "proofTask.adopted"
    : counterexample
      ? "proofTask.refutation"
      : `proofTask.states.${state}`;
  const phaseText = phase ? t(`proofTask.phases.${phase}`, { defaultValue: "" }) : "";
  function stop(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!policy || !task.data?.can_stop || action.isPending) return;
    const reason = String(new FormData(event.currentTarget).get("reason") ?? "").trim();
    if (reason) action.mutate({ kind: "stop", details: { policy_id: policy.id, reason } });
  }
  return (
    <div className="project-entry-form">
      <h3>{title}</h3>
      <p className="project-entry-status" role="status">
        {t(stateKey)}
      </p>
      {phaseText && <p className="project-entry-note">{phaseText}</p>}
      {policy?.route_parallelism && policy.route_parallelism > 1 && (
        <p className="project-entry-note">
          {t("proofTask.routeSummary", { width: policy.route_parallelism, stall: policy.route_stall_limit })}
        </p>
      )}
      {model && (
        <p className="project-entry-note">
          {t("proofTask.selectedModel", {
            model: `${t(`team.providers.${model.provider}`)} · ${connectionModelLabel(t, model)}`,
          })}
        </p>
      )}
      {model && Boolean(usage?.length) && (
        <details>
          <summary>{t("proofTask.usage")}</summary>
          <ol>
            {usage?.map(({ input_tokens, output_tokens, cost_usd }, index) => (
              <li key={index}>
                {[
                  input_tokens != null && t("proofTask.inputTokens", { count: input_tokens }),
                  output_tokens != null && t("proofTask.outputTokens", { count: output_tokens }),
                  cost_usd != null && t("proofTask.cost", { value: cost_usd }),
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </li>
            ))}
          </ol>
        </details>
      )}
      {recordedModelUsage && recordedModelUsage.total.recorded_attempts > 0 && (
        <RecordedUsageSummary usage={recordedModelUsage} />
      )}
      {blocker && (
        <p className="project-entry-note">
          {t(`errors.${blocker.startsWith("proof_task.") ? blocker : "proof_task." + blocker}`, {
            defaultValue: t("proofTask.actionNeeded"),
          })}
        </p>
      )}
      {scope.proposition && (
        <section>
          <h4>{t("proofTask.statement")}</h4>
          <LeanStatement text={scope.proposition} />
        </section>
      )}
      {scope.basis.length > 0 && (
        <details>
          <summary>{t("proofTask.basis")}</summary>
          <ul className="project-entry-items">
            {scope.basis.map((premise, index) => (
              <li className="project-entry-item" key={index}>
                {premise.label && <strong>{premise.label}</strong>}
                {premise.statement && <p>{premise.statement}</p>}
                {premise.formal != null && (
                  <LeanStatement
                    text={
                      typeof premise.formal === "string"
                        ? premise.formal
                        : (premise.formal.lean?.proposition ?? JSON.stringify(premise.formal, null, 2))
                    }
                  />
                )}
              </li>
            ))}
          </ul>
        </details>
      )}
      {scope.omitted_basis > 0 && (
        <p className="project-entry-note">{t("proofTask.moreBasis", { count: scope.omitted_basis })}</p>
      )}
      {obligations && obligations.length > 0 && (
        <details open>
          <summary>{t("proofTask.obligations")}</summary>
          <ul className="project-entry-items">
            {obligations.map(({ proposition, verified }, index) => (
              <li className="project-entry-item" key={index}>
                <p>{t(verified ? "status.verified" : "status.unsolved")}</p>
                <LeanStatement text={proposition} />
              </li>
            ))}
          </ul>
        </details>
      )}
      {decisions.length > 0 && (
        <section>
          <h4>{t("proofTask.decisions")}</h4>
          <ul>
            {decisions.map(({ kind, question }, index) => (
              <li key={index}>
                {question || t(`review.kinds.${kind}`, { defaultValue: t("proofTask.actionNeeded") })}
              </li>
            ))}
          </ul>
        </section>
      )}
      {receipt && (
        <p className="project-entry-note">
          {t("proofTask.evidence", {
            status: t(`status.${receipt.review_status}`, { defaultValue: t("proofTask.unknownReviewStatus") }),
          })}
        </p>
      )}
      {Boolean(decisions.length || receipt) && <a href={destinationHref("review")}>{t("proofTask.openReview")}</a>}
      {action.error &&
        (looksLikeLeanDiagnostic(action.error.message) ? (
          <LeanErrorBanner rawLog={action.error.message} />
        ) : (
          <p className="project-entry-status" role="alert">
            {t(`errors.${action.error.message}`, { defaultValue: t("projectEntry.failed") })}
          </p>
        ))}
      {choosingConnection && connections.isError && (
        <p className="project-entry-status" role="alert">
          {t("errors.connection.unavailable")}
        </p>
      )}
      {task.data.can_start && scope.token && (
        <StartTaskForm
          key={scope.token + ":" + (policy?.fingerprint ?? "") + ":" + (state === "stopped")}
          token={scope.token}
          policy={state === "stopped" ? null : policy}
          localModelAllowed={task.data.local_model_allowed}
          externalModelAllowed={task.data.external_model_allowed === true}
          connections={(connections.data?.connections ?? []).filter(dispatchableConnection)}
          requiresExternal={state === "stopped"}
          pending={action.isPending}
          onStart={(details) => action.mutate({ kind: "start", details })}
        />
      )}
      {task.data.can_stop && policy && (
        <form className="project-entry-form" onSubmit={stop}>
          <label>
            {t("proofTask.stopReason")}
            <input name="reason" maxLength={500} required />
          </label>
          <div className="project-entry-buttons">
            <Button unstyled className="button" type="submit" disabled={action.isPending}>
              {t("proofTask.stop")}
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
