import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  useStopAutomation,
  type AutomationApproval,
  type AutomationReview,
  type AutomationTemplateId,
} from "../api/automation";
import { useProgress, type Policy } from "../api/sections";
import {
  AutomationDialog,
  AutomationTemplateCards,
  automationDescription,
  automationError,
} from "../components/AutomationDialog";
import { EmptyState } from "../components/EmptyState";
import { RoleModelsCard } from "../components/RoleModelsCard";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { destinationHref, openInDestinationLabel } from "../shell/spaces";
import { statusText, timeText } from "../workbench/text";
import "../styles/automation.css";

const FILTERS = ["all", "active", "proposed", "stopped"] as const;

function bucket(policy: Policy): (typeof FILTERS)[number] {
  if (policy.stopped_at) return "stopped";
  if (!policy.approved_at) return "proposed";
  return "active";
}

// Saved Lean rules have an empty generic action list. Older proposals used a single Lean action.
function reviewOf(row: Policy): AutomationReview {
  const policy = row.policy;
  const lean = policy?.lean;
  const actions = policy?.actions;
  const template = lean || actions?.includes("lean") ? "lean-reuse" : actions?.length ? "proof" : "observe";
  return {
    policy_id: row.id,
    claim_id: row.claim_id,
    claim_title: row.claim_title,
    fingerprint: row.policy_sha256 ?? "",
    state: row.state,
    approved: Boolean(row.approved_at),
    stopped: Boolean(row.stopped_at),
    template,
    metric: policy?.metric ?? null,
    actions: actions ?? null,
    model_rounds: lean?.model_rounds ?? policy?.lean_model_rounds ?? 0,
    on_device: Boolean(lean?.private_model),
    requires_connection_review: Boolean(lean?.public_model),
    route_parallelism: lean?.route_parallelism,
    route_stall_limit: lean?.route_stall_limit,
    budget_seconds: policy?.budget_seconds ?? null,
    max_rounds: policy?.max_rounds ?? null,
  };
}

type Opened = { template?: AutomationTemplateId; proposal?: AutomationReview } | null;

export function ProgressPage({
  session,
  sub,
  onOpen,
  onProofTask,
}: {
  session: string;
  sub: string;
  onProofTask: (claim: string) => void;
  onOpen: (claimId: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const progress = useProgress(session);
  const [opened, setOpened] = useState<Opened>(null);
  const [notice, setNotice] = useState("");
  const policies = progress.data?.policies ?? [];
  const filter = (FILTERS as readonly string[]).includes(sub) ? (sub as (typeof FILTERS)[number]) : "all";
  const shown = policies.filter((policy) => filter === "all" || bucket(policy) === filter);
  const empty = progress.isSuccess && policies.length === 0;

  function approved(result: AutomationApproval) {
    setNotice(t(`automation.run.${result.run}`));
  }

  const newButton = (
    <button type="button" className="button primary" onClick={() => setOpened({})}>
      {t("automation.new")}
    </button>
  );

  return (
    <SectionLayout
      title={t("rail.progress")}
      // #94: the filters only help once rules exist.
      groups={
        empty
          ? []
          : [
              {
                entries: FILTERS.map((key) => ({
                  key,
                  label: t(`progressPage.filter.${key}`),
                  href: destinationHref("progress", key === "all" ? "" : key),
                  current: filter === key,
                  count: key === "all" ? policies.length : policies.filter((policy) => bucket(policy) === key).length,
                })),
              },
            ]
      }
    >
      <PageHead
        title={t(empty ? "rail.progress" : `progressPage.filter.${filter}`)}
        note={t("progressPage.note")}
        actions={empty ? undefined : newButton}
      />
      <div className="page-body">
        {notice && (
          <p className="automation-notice" role="status">
            {notice}
          </p>
        )}
        {progress.isError ? (
          // #328: an unavailable list says so and can be retried.
          <EmptyState
            title={t("progressPage.unavailable")}
            reason={t("progressPage.unavailableReason")}
            action={{ label: t("agentWork.retry"), onClick: () => void progress.refetch() }}
          />
        ) : progress.isPending ? (
          <Empty>{t("common.loading")}</Empty>
        ) : empty ? (
          <section className="automation-empty" aria-labelledby="automation-empty-title">
            <h2 id="automation-empty-title">{t("automation.empty.title")}</h2>
            <p>{t("automation.empty.body")}</p>
            <AutomationTemplateCards onChoose={(template) => setOpened({ template })} />
            <div className="automation-empty-actions">{newButton}</div>
          </section>
        ) : shown.length === 0 ? (
          <EmptyState
            title={t(`progressPage.noneIn.${filter}`)}
            reason={t("progressPage.noneReason")}
            action={{ label: t("progressPage.showAll"), href: destinationHref("progress") }}
          />
        ) : (
          <div className="policy-cards">
            {shown.map((policy) => (
              <PolicyCard
                key={policy.id}
                session={session}
                policy={policy}
                language={i18n.language}
                onOpen={onOpen}
                onReview={(proposal) =>
                  proposal.requires_connection_review ? onProofTask(proposal.claim_id) : setOpened({ proposal })
                }
              />
            ))}
          </div>
        )}
        {progress.isSuccess && <RoleModelsCard session={session} />}
      </div>
      {opened && (
        <AutomationDialog
          session={session}
          template={opened.template}
          proposal={opened.proposal}
          onApproved={approved}
          onProofTask={onProofTask}
          onClose={() => setOpened(null)}
        />
      )}
    </SectionLayout>
  );
}

function PolicyCard({
  session,
  policy,
  language,
  onOpen,
  onReview,
}: {
  session: string;
  policy: Policy;
  language: string;
  onOpen: (claimId: string) => void;
  onReview: (proposal: AutomationReview) => void;
}) {
  const { t } = useTranslation();
  const state = bucket(policy);
  const stop = useStopAutomation(session);
  const [stopping, setStopping] = useState(false);
  const [reason, setReason] = useState("");
  const [failure, setFailure] = useState("");
  const review = reviewOf(policy);

  async function confirmStop() {
    if (!reason.trim() || stop.isPending) return;
    setFailure("");
    try {
      await stop.mutateAsync({ policy_id: policy.id, reason: reason.trim() });
      setStopping(false);
    } catch (error) {
      setFailure(automationError(t, error));
    }
  }

  return (
    <article className="policy-card">
      <header>
        <div className="name">
          <strong>{policy.claim_title || t("sidebar.untitled")}</strong>
          <span>{t(automationDescription(review, "name"))}</span>
        </div>
        <span className="pill" data-tone={state === "proposed" ? "warn" : undefined}>
          <span className="status-dot" data-tone={state === "active" ? "ok" : state === "proposed" ? "warn" : "none"} />
          {t(`progressPage.state.${state}`)}
        </span>
        <div className="automation-card-actions">
          {state === "proposed" && policy.policy_sha256 && (
            <button type="button" className="button primary" onClick={() => onReview(review)}>
              {t(review.requires_connection_review ? "automation.reviewConnection" : "automation.reviewAndApprove")}
            </button>
          )}
          {state !== "stopped" && !stopping && (
            <button
              type="button"
              className="button"
              onClick={() => {
                setReason(t("automation.stopDefault"));
                setStopping(true);
              }}
            >
              {t("automation.stop")}
            </button>
          )}
          <button type="button" className="button" onClick={() => onOpen(policy.claim_id)}>
            {openInDestinationLabel(t, "map")}
          </button>
        </div>
      </header>
      {stopping && (
        <div className="automation-stop" role="group" aria-label={t("automation.stop")}>
          <label>
            {t("automation.stopReason")}
            <input value={reason} maxLength={2000} onChange={(event) => setReason(event.target.value)} />
          </label>
          <p>{t("automation.stopNote")}</p>
          <div className="choices">
            <button
              type="button"
              className="button danger"
              disabled={!reason.trim() || stop.isPending}
              onClick={() => void confirmStop()}
            >
              {t("automation.stopConfirm")}
            </button>
            <button type="button" className="button" onClick={() => setStopping(false)}>
              {t("common.cancel")}
            </button>
          </div>
          {failure && <p role="alert">{failure}</p>}
        </div>
      )}
      <dl className="facts">
        <dt>{t("progressPage.now")}</dt>
        <dd>
          {policy.state ? t(`progressPage.states.${policy.state}`, { defaultValue: statusText(t, policy.state) }) : "—"}
        </dd>
        <dt>{t("progressPage.lastRun")}</dt>
        <dd>
          {policy.last_run_at
            ? `${timeText(language, policy.last_run_at, true)} · ${t(`activityState.${policy.last_status}`, { defaultValue: policy.last_status ?? "" })}`
            : t("progressPage.never")}
          {policy.last_reason ? ` — ${policy.last_reason}` : ""}
        </dd>
        <dt>{t("progressPage.approved")}</dt>
        <dd>
          {policy.approved_at
            ? `${policy.approved_by ?? ""} · ${timeText(language, policy.approved_at, true)}`
            : t("progressPage.notApproved")}
        </dd>
        {policy.stopped_at && (
          <>
            <dt>{t("progressPage.stopped")}</dt>
            <dd>{`${timeText(language, policy.stopped_at, true)}${policy.stop_reason ? " — " + policy.stop_reason : ""}`}</dd>
          </>
        )}
      </dl>
    </article>
  );
}
