import { Button } from "../ui/Button";
import { useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  useStopAutomation,
  usePauseAutomation,
  type AutomationApproval,
  type AutomationReview,
  type AutomationTemplateId,
} from "../api/automation";
import { useProgress, type Policy } from "../api/sections";
import {
  AutomationDialog,
  AutomationTemplateCards,
  FrozenScope,
  automationDescription,
  automationError,
} from "../components/AutomationDialog";
import { EmptyState } from "../components/EmptyState";
import { NotificationsInboxView } from "../components/NotificationsInboxView";
import { RoleModelsCard } from "../components/RoleModelsCard";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { destinationHref, openInDestinationLabel } from "../shell/spaces";
import { StatusMark } from "../ui/StatusMark";
import { activityStateText, proofReason, timeText } from "../workbench/text";
import "../styles/automation.css";

const FILTERS = ["all", "active", "paused", "proposed", "stopped"] as const;

function bucket(policy: Policy): (typeof FILTERS)[number] {
  if (policy.stopped_at) return "stopped";
  if (!policy.approved_at) return "proposed";
  return policy.paused || policy.state === "paused" ? "paused" : "active";
}

// Saved Lean rules have an empty generic action list. Older proposals used a single Lean action.
function reviewOf(row: Policy): AutomationReview {
  const policy = row.policy;
  const lean = policy?.lean;
  const actions = policy?.actions;
  const template = lean || actions?.includes("lean") ? "lean-reuse" : actions?.length ? "proof" : "observe";
  return {
    policy_id: row.id,
    statement: row.statement,
    packet_id: row.packet_id,
    packet_sha256: row.packet_sha256,
    contract_sha256: row.contract_sha256,
    lean_statement_id: lean?.statement_id,
    lean_statement_sha256: lean?.statement_sha256,
    priority: policy?.priority,
    proof_max_attempts: policy?.proof_max_attempts,
    proof_timeout_seconds: policy?.proof_timeout_seconds,
    paused: row.paused,
    pause_revision: row.pause_revision,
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

type Opened = { template?: AutomationTemplateId | "blank"; proposal?: AutomationReview } | null;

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
  const notificationsView = sub === "notifications";
  const filter = (FILTERS as readonly string[]).includes(sub) ? (sub as (typeof FILTERS)[number]) : "all";
  const shown = policies.filter((policy) => filter === "all" || bucket(policy) === filter);
  const empty = progress.isSuccess && policies.length === 0;

  function approved(result: AutomationApproval) {
    setNotice(t(`automation.run.${result.run}`));
  }

  const newButton = (
    <Button unstyled type="button" className="button primary" onClick={() => setOpened({})}>
      {t("automation.new")}
    </Button>
  );

  return (
    <SectionLayout
      title={t("rail.progress")}
      // #94: the filters only help once rules exist; #114 adds reminders & notifications alongside them.
      groups={[
        ...(empty
          ? []
          : [
              {
                entries: FILTERS.map((key) => ({
                  key,
                  label: t(`progressPage.filter.${key}`),
                  href: destinationHref("progress", key === "all" ? "" : key),
                  current: !notificationsView && filter === key,
                  count: key === "all" ? policies.length : policies.filter((policy) => bucket(policy) === key).length,
                })),
              },
            ]),
        {
          name: t("notifications.groupTitle"),
          entries: [
            {
              key: "notifications",
              label: t("notifications.navTitle"),
              href: destinationHref("progress", "notifications"),
              current: notificationsView,
            },
          ],
        },
      ]}
    >
      {notificationsView ? (
        <>
          <PageHead title={t("notifications.navTitle")} note={t("notifications.subtitle")} />
          <NotificationsInboxView session={session} />
        </>
      ) : (
        <>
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
                <AutomationTemplateCards primaryAction={newButton} onChoose={(template) => setOpened({ template })} />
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
        </>
      )}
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
  const pause = usePauseAutomation(session);
  type Action = "stop" | "pause" | "resume";
  const [pending, setPending] = useState<{ action: Action; revision?: number | null; fingerprint: string } | null>(
    null,
  );
  const busy = stop.isPending || pause.isPending;
  const supportsPause = (state === "active" || state === "paused") && Boolean(policy.policy_sha256);
  const actions: Action[] = [];
  if (supportsPause && policy.pause_revision != null) actions.push(state === "paused" ? "resume" : "pause");
  if (state !== "stopped") actions.push("stop");
  const toggleButton = useRef<HTMLButtonElement>(null);
  const removeButton = useRef<HTMLButtonElement>(null);
  const reasonInput = useRef<HTMLInputElement>(null);
  const returnTo = useRef<Action | null>(null);
  const [reason, setReason] = useState("");
  const [failure, setFailure] = useState("");
  const review = reviewOf(policy);
  const lastStatus = policy.last_status ? activityStateText(t, policy.last_status) : "";
  const reasonText = policy.last_reason ? proofReason(t, policy.last_reason) : "";
  const original = [policy.last_status, policy.last_reason].filter(Boolean).join(" · ");

  useLayoutEffect(() => {
    if (pending) {
      reasonInput.current?.focus();
    } else if (returnTo.current) {
      const button = returnTo.current === "stop" ? removeButton : toggleButton;
      button.current?.focus();
      returnTo.current = null;
    }
  }, [pending]);

  function promptAction(action: Action) {
    returnTo.current = action;
    setFailure("");
    setReason(t(`automation.${action}Default`));
    setPending({ action, revision: policy.pause_revision, fingerprint: review.fingerprint });
  }

  async function confirm() {
    if (!pending || !reason.trim() || busy) return;
    setFailure("");
    const input = { policy_id: policy.id, reason: reason.trim() };
    try {
      if (pending.action === "stop") await stop.mutateAsync(input);
      else if (pending.revision != null)
        await pause.mutateAsync({
          ...input,
          revision: pending.revision,
          fingerprint: pending.fingerprint,
          paused: pending.action === "pause",
        });
      setPending(null);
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
        <span className="pill">
          <StatusMark kind="automation" value={state} />
          {t(`progressPage.state.${state}`)}
        </span>
        <div className="automation-card-actions">
          {state === "proposed" && !pending && policy.policy_sha256 && (
            <Button unstyled type="button" className="button primary" onClick={() => onReview(review)}>
              {t(review.requires_connection_review ? "automation.reviewConnection" : "automation.reviewAndApprove")}
            </Button>
          )}
          {!pending && supportsPause && policy.pause_revision == null && (
            <small>{t("automation.errors.upgrade")}</small>
          )}
          {!pending &&
            actions.map((action) => (
              <Button
                unstyled
                key={action}
                ref={action === "stop" ? removeButton : toggleButton}
                type="button"
                className="button"
                onClick={() => promptAction(action)}
              >
                {t(`automation.${action}`)}
              </Button>
            ))}
          <Button unstyled type="button" className="button" onClick={() => onOpen(policy.claim_id)}>
            {openInDestinationLabel(t, "map")}
          </Button>
        </div>
      </header>
      {pending && state !== "stopped" && (
        <div
          className="automation-stop"
          role="group"
          aria-label={t(`automation.${pending.action}`)}
          onKeyDown={(event) => {
            if (event.key !== "Escape" || event.defaultPrevented || event.nativeEvent.isComposing) return;
            event.preventDefault();
            event.stopPropagation();
            if (!busy) setPending(null);
          }}
        >
          <label>
            {t(`automation.${pending.action}Reason`)}
            <input
              ref={reasonInput}
              value={reason}
              maxLength={2000}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <p>{t(`automation.${pending.action}Note`)}</p>
          <div className="choices">
            <Button
              unstyled
              type="button"
              className={pending.action === "stop" ? "button danger" : "button primary"}
              disabled={!reason.trim() || busy}
              onClick={() => void confirm()}
            >
              {t(`automation.${pending.action}Confirm`)}
            </Button>
            <Button unstyled type="button" className="button" disabled={busy} onClick={() => setPending(null)}>
              {t("common.cancel")}
            </Button>
          </div>
          {failure && <p role="alert">{failure}</p>}
        </div>
      )}
      <dl className="facts">
        <dt>{t("progressPage.now")}</dt>
        <dd>
          {policy.state
            ? t(`progressPage.states.${policy.state}`, { defaultValue: activityStateText(t, policy.state) })
            : "—"}
        </dd>
        <dt>{t("progressPage.lastRun")}</dt>
        <dd>
          {policy.last_run_at
            ? [timeText(language, policy.last_run_at, true), lastStatus].filter(Boolean).join(" · ")
            : policy.observation_at
              ? `${timeText(language, policy.observation_at, true)} · ${t("progressPage.observation")}`
              : t("progressPage.never")}
          {reasonText && reasonText !== lastStatus ? ` — ${reasonText}` : ""}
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
      {original && (
        <details className="automation-scope">
          <summary>{t("activityCopy.original")}</summary>
          <p>{original}</p>
        </details>
      )}
      <FrozenScope review={review} />
    </article>
  );
}
