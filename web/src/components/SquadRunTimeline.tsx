import { Button } from "../ui/Button";
import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useAgentWorkTask } from "../api/agentWork";
import { ApiError } from "../api/client";
import { newResearchIssueHref } from "../shell/route";
import { destinationHref } from "../shell/spaces";
import {
  applyReviewedPatch,
  confirmRetirement,
  downloadReviewedPatch,
  previewRetirement,
  type ApplyWritebackResult,
  type RetirementPreview,
  reviewedPatchTask,
  reviewedPremiseSelection,
  updateWritebackConsent,
  useRunSource,
  writebackConsentKey,
  type SquadRun,
  type SquadStep,
} from "../api/squadRuns";
import { DirectoryFact, InputPins, squadRunError } from "./SquadRunApproval";
import { ScopePremiseReview } from "./ScopePremiseReview";
import { TechnicalDetails } from "./TechnicalDetails";

function RecordedDelivery({ session, step, premise }: { session: string; step: SquadStep; premise: boolean }) {
  const { t } = useTranslation();
  const task = useAgentWorkTask(session, step.task_id);
  if (task.isPending) return <p role="status">{t("common.loading")}</p>;
  if (task.isError || task.data.delivery_sha256 !== step.result_sha256 || !task.data.delivery) {
    return <p role="alert">{t("squadRun.errors.receipt_unavailable")}</p>;
  }
  const delivery = task.data.delivery;
  return (
    <section className="squad-stack" aria-label={t("squadRun.delivery")}>
      <h5>{delivery.summary}</h5>
      {premise && !delivery.body.startsWith("> ") ? (
        <TechnicalDetails>
          <pre className="code-block">{delivery.body}</pre>
        </TechnicalDetails>
      ) : (
        <p className="squad-delivery-body">{premise ? delivery.body.slice(2) : delivery.body}</p>
      )}
      {delivery.checks.length > 0 && (
        <ul>
          {delivery.checks.map((check, index) => (
            <li key={index}>{check}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

function StageReceipt({
  session,
  step,
  role,
  premise,
}: {
  session: string;
  step: SquadStep;
  role?: string;
  premise: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const label = t(`squadRun.stages.${step.stage}`);
  return (
    <li className="squad-stack">
      <h4>
        {label}
        {role && <> · {role}</>}
      </h4>
      {step.verdict && <p>{t(`squadRun.verdict.${step.verdict}`)}</p>}
      {step.error && <p>{squadRunError(t, step.error, "blocker")}</p>}
      <TechnicalDetails>
        <dl className="squad-facts">
          <dt>{t("squadRun.taskIdentity")}</dt>
          <dd className="mono">{step.task_id}</dd>
          <dt>{t("squadRun.generation")}</dt>
          <dd>{step.generation}</dd>
          {step.predecessor_sha256 && (
            <>
              <dt>{t("squadRun.predecessor")}</dt>
              <dd className="mono">{step.predecessor_sha256}</dd>
            </>
          )}
          {step.result_sha256 && (
            <>
              <dt>{t("squadRun.receipt")}</dt>
              <dd className="mono">{step.result_sha256}</dd>
            </>
          )}
        </dl>
      </TechnicalDetails>
      {step.result_sha256 && (
        <div className="project-entry-buttons">
          <Button unstyled type="button" className="button" aria-expanded={open} onClick={() => setOpen(!open)}>
            {t(open ? "squadRun.hideDelivery" : "squadRun.openDelivery", { stage: label })}
          </Button>
        </div>
      )}
      {open && <RecordedDelivery session={session} step={step} premise={premise} />}
    </li>
  );
}

function SnapshotFiles({ session, run, digest }: { session: string; run: string; digest: string }) {
  const { t } = useTranslation();
  const source = useRunSource(session, run, digest);
  if (source.isPending) return <p role="status">{t("common.loading")}</p>;
  if (source.isError) return <p role="alert">{squadRunError(t, source.error, "snapshot_failed")}</p>;
  return (
    <ul className="squad-source-files">
      {source.data.source_files.map(({ reference_id, sha256, path, text }) => (
        <li key={reference_id}>
          <h4>{path || reference_id}</h4>
          <pre>{text}</pre>
          <TechnicalDetails>
            <dl className="squad-facts">
              <dt>{t("squadRun.digest")}</dt>
              <dd className="mono">{sha256}</dd>
            </dl>
          </TechnicalDetails>
        </li>
      ))}
    </ul>
  );
}

export function RunAssignments({ run }: { run: SquadRun }) {
  const { t } = useTranslation();
  return (
    <>
      <dt>{t("teamSquads.roles.executor")}</dt>
      <dd>{run.scopes.executor.agent_name}</dd>
      <dt>{t("teamSquads.roles.reviewer")}</dt>
      <dd>{run.scopes.reviewer.agent_name}</dd>
      <DirectoryFact directory={run.plan.source_directory} />
    </>
  );
}

function ApplyReviewedPatch({ session, workspace, run }: { session: string; workspace: string; run: string }) {
  const { t } = useTranslation();
  const queries = useQueryClient();
  const [result, setResult] = useState<ApplyWritebackResult>();
  const [pending, setPending] = useState<"apply" | "consent" | "download">();
  const [error, setError] = useState<"apply" | "download">();
  const busy = useRef(false);

  async function apply(grantConsent = false) {
    if (busy.current) return;
    busy.current = true;
    setPending(grantConsent ? "consent" : "apply");
    setError(undefined);
    try {
      if (grantConsent) {
        const updated = await updateWritebackConsent(session, { consented: true });
        queries.setQueryData(writebackConsentKey(session, workspace), updated);
      }
      setResult(await applyReviewedPatch(session, run));
    } catch {
      setError("apply");
    } finally {
      busy.current = false;
      setPending(undefined);
    }
  }

  async function download() {
    if (busy.current) return;
    busy.current = true;
    setPending("download");
    setError(undefined);
    try {
      await downloadReviewedPatch(session, run);
    } catch {
      setError("download");
    } finally {
      busy.current = false;
      setPending(undefined);
    }
  }

  const applied = result?.status === "applied" || result?.status === "already_applied";
  const appliedCount = result?.receipt?.applied_files?.length ?? 1;
  const primaryConflict = result?.conflicts[0];

  return (
    <div className="squad-stack">
      <div className="project-entry-buttons">
        {!applied && (
          <Button
            unstyled
            type="button"
            className="button primary"
            disabled={Boolean(pending)}
            onClick={() => void apply(false)}
          >
            {t(pending === "apply" ? "squadRun.writeback.applying" : "squadRun.writeback.apply")}
          </Button>
        )}
        <Button unstyled type="button" className="button" disabled={Boolean(pending)} onClick={() => void download()}>
          {t(pending === "download" ? "squadRun.writeback.downloading" : "squadRun.writeback.download")}
        </Button>
      </div>
      {applied && (
        <p role="status">
          {t(
            result?.status === "already_applied" ? "squadRun.writeback.alreadyApplied" : "squadRun.writeback.applied",
            { count: appliedCount },
          )}
        </p>
      )}
      {result?.status === "consent_required" && (
        <div className="squad-stack">
          <p role="status">{t("squadRun.writeback.consentRequired")}</p>
          <div className="project-entry-buttons">
            <Button
              unstyled
              type="button"
              className="button primary"
              disabled={Boolean(pending)}
              onClick={() => void apply(true)}
            >
              {t("squadRun.writeback.allowAndApply")}
            </Button>
          </div>
        </div>
      )}
      {result?.status === "conflict" && (
        <p role="alert">
          {t(`squadRun.writeback.conflicts.${primaryConflict?.reason ?? "default"}`, {
            path: primaryConflict?.path ?? "",
            defaultValue: t("squadRun.writeback.conflicts.default"),
          })}
        </p>
      )}
      {error && (
        <p role="alert">
          {t(error === "download" ? "squadRun.writeback.downloadFailed" : "squadRun.writeback.applyFailed")}
        </p>
      )}
    </div>
  );
}

function RetireDirectory({ session, run }: { session: string; run: string }) {
  const { t } = useTranslation();
  const [preview, setPreview] = useState<RetirementPreview>();
  const [complete, setComplete] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<"held" | "unavailable" | "unknown">();
  const busy = useRef(false);

  async function act() {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setError(undefined);
    try {
      if (preview) {
        await confirmRetirement(session, run, preview);
        setComplete(true);
      } else {
        const checked = await previewRetirement(session, run);
        if (checked.state === "retired_preserved") setComplete(true);
        else setPreview(checked);
      }
    } catch (err) {
      setPreview(undefined);
      const held = err instanceof ApiError && err.status === 409 && err.message === "agentWork.stale";
      setError(held ? "held" : preview ? "unknown" : "unavailable");
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  if (complete) return <p role="status">{t("squadRun.retirement.preserved")}</p>;
  return (
    <div className="squad-stack">
      {error && <p role="alert">{t(`squadRun.retirement.${error}`)}</p>}
      {preview && (
        <p>{t(preview.state === "retiring" ? "squadRun.retirement.interrupted" : "squadRun.retirement.explain")}</p>
      )}
      <div className="project-entry-buttons">
        <Button unstyled type="button" className="button" disabled={pending} onClick={() => void act()}>
          {t(
            preview ? "squadRun.retirement.confirm" : error ? "squadRun.retirement.retry" : "squadRun.retirement.open",
          )}
        </Button>
        {preview && (
          <Button unstyled type="button" className="button" disabled={pending} onClick={() => setPreview(undefined)}>
            {t("common.cancel")}
          </Button>
        )}
      </div>
    </div>
  );
}

export function SquadRunTimeline({ session, run }: { session: string; run: SquadRun }) {
  const { t } = useTranslation();
  const [showSnapshot, setShowSnapshot] = useState(false);
  const snapshot = run.plan.source_snapshot;
  const patchTask = reviewedPatchTask(run);
  const premise = reviewedPremiseSelection(run);
  const [openReview, setOpenReview] = useState<string>();
  const responsible = Object.values(run.scopes).find(({ agent_id }) => agent_id === run.progress.responsible_agent_id);
  return (
    <div className="page-body agent-work-body squad-stack">
      <section className="agent-work-section squad-stack" aria-label={t("squadRun.progress")}>
        <dl className="squad-facts">
          <dt>{t("squadRun.squad")}</dt>
          <dd>
            {run.plan.squad.name} · {t("squadRun.revision", { revision: run.plan.squad.revision })}
          </dd>
          <RunAssignments run={run} />
          <dt>{t("squadRun.state")}</dt>
          <dd role="status">{t(`squadRun.states.${run.state}`)}</dd>
          <dt>{t("squadRun.stage")}</dt>
          <dd>{t(`squadRun.stages.${run.stage}`)}</dd>
          {responsible && (
            <>
              <dt>{t("squadRun.responsible")}</dt>
              <dd>{responsible.agent_name}</dd>
            </>
          )}
        </dl>
        {run.progress.archived && <p>{t("squadRun.archived")}</p>}
        {run.progress.blocker && <p role="alert">{squadRunError(t, run.progress.blocker, "blocker")}</p>}
        {run.reconciliation && <p>{t("squadRun.reconciled", { reason: run.reconciliation.reason })}</p>}
      </section>
      <section className="agent-work-section squad-stack">
        <h3>{t("squadRun.timeline")}</h3>
        {run.steps.length ? (
          <ol className="squad-timeline">
            {run.steps.map((step) => {
              const role = run.plan.template.stages.find(({ id }) => id === step.stage)?.role;
              return (
                <StageReceipt
                  key={step.task_id}
                  session={session}
                  step={step}
                  premise={
                    run.plan.output === "scope_premise_v1" && (step.stage === "execute" || step.stage === "rework")
                  }
                  role={role && run.scopes[role].agent_name}
                />
              );
            })}
          </ol>
        ) : (
          <p>{t("squadRun.noStages")}</p>
        )}
      </section>
      {run.report && (
        <section className="agent-work-section squad-stack">
          <h3>{t("squadRun.finalReport")}</h3>
          <p>{run.report.outcome === "passed" ? t("squadRun.passed") : t("squadRun.stopped")}</p>
          <p>{t("squadRun.receiptCount", { count: run.report.receipts.length })}</p>
          {run.report.outcome === "passed" && !run.progress.archived && !run.archived_workspace_id && (
            <div className="squad-stack" aria-label={t("squadRun.promotion.title")}>
              {run.plan.workflow?.promotion_policy && (
                <p className="inline-note">
                  {t("squadRun.promotion.policySummary", {
                    policy: t(`teamSquads.promotionPolicies.${run.plan.workflow.promotion_policy}`),
                  })}
                </p>
              )}
              <div className="project-entry-buttons">
                <a className="button" href={destinationHref("agent-work", "results")}>
                  {t("squadRun.promotion.openResults")}
                </a>
                <a className="button" href={newResearchIssueHref(run.plan.scope_target?.claim_id)}>
                  {t("squadRun.promotion.followUp")}
                </a>
              </div>
            </div>
          )}
          {premise &&
            (openReview === run.id ? (
              <ScopePremiseReview
                key={JSON.stringify([
                  session,
                  run.id,
                  premise.task_id,
                  premise.delivery_sha256,
                  premise.acceptingReview,
                ])}
                session={session}
                workspace={run.workspace_id}
                selected={premise}
              />
            ) : (
              <Button unstyled type="button" className="button" onClick={() => setOpenReview(run.id)}>
                {t("squadRun.reviewPremise")}
              </Button>
            ))}
          {patchTask && <a href={destinationHref("agent-work", patchTask)}>{t("squadRun.openReviewedPatch")}</a>}
          {patchTask &&
            !run.progress.archived &&
            !run.archived_workspace_id &&
            run.report.id === run.id &&
            run.report.offer_id === run.offer_id &&
            run.plan.workspace_id === run.workspace_id && (
              <ApplyReviewedPatch
                key={[session, run.workspace_id, run.id, patchTask].join(":")}
                session={session}
                workspace={run.workspace_id}
                run={run.id}
              />
            )}
          {patchTask &&
            !run.progress.archived &&
            !run.archived_workspace_id &&
            run.report.id === run.id &&
            run.report.offer_id === run.offer_id &&
            run.plan.workspace_id === run.workspace_id &&
            run.plan.source_directory?.mode === "isolated" && (
              <RetireDirectory
                key={[
                  session,
                  run.workspace_id,
                  run.id,
                  run.plan.id,
                  run.plan.source_directory.source_revision,
                  patchTask,
                ].join(":")}
                session={session}
                run={run.id}
              />
            )}
        </section>
      )}
      {snapshot && (
        <section className="agent-work-section squad-stack">
          <h3>{t("squadRun.snapshot")}</h3>
          <p>{t("squadRun.snapshotSize", { files: snapshot.file_count, bytes: snapshot.byte_count })}</p>
          <TechnicalDetails>
            <dl className="squad-facts">
              <dt>{t("squadRun.digest")}</dt>
              <dd className="mono">{snapshot.sha256}</dd>
            </dl>
          </TechnicalDetails>
          <div className="project-entry-buttons">
            <Button
              unstyled
              type="button"
              className="button"
              aria-expanded={showSnapshot}
              onClick={() => setShowSnapshot(!showSnapshot)}
            >
              {t(showSnapshot ? "squadRun.hideSource" : "squadRun.openSource")}
            </Button>
          </div>
          {showSnapshot && <SnapshotFiles session={session} run={run.id} digest={snapshot.sha256} />}
        </section>
      )}
      {run.plan.offer.inputs.length > 0 && <InputPins pins={run.plan.offer.inputs} />}
    </div>
  );
}
