// SPDX-License-Identifier: Apache-2.0
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  canManageAgentWork,
  useAgentWorkActions,
  useAgentWorkTask,
  type AgentWorkDecision,
  type AgentWorkRetryPreview,
  type AgentWorkSummary,
  type AgentWorkTask,
} from "../../api/agentWork";
import { reviewedPatchTask, useSquadRun } from "../../api/squadRuns";
import { readResultsTaskOrigin, returnToResults } from "../../shell/resultsReturn";
import { squadRunHref } from "../../shell/route";
import { canNavigateWork, useWork } from "../../shell/workContext";
import { describeAgentTask } from "../../shell/workDescriptions";
import { Button } from "../../ui/Button";
import { EmptyState } from "../EmptyState";
import { Chevron } from "../Icons";
import { Empty } from "../SectionLayout";
import { RunAssignments } from "../SquadRunTimeline";
import { TechnicalDetails } from "../TechnicalDetails";
import { timeText } from "../../workbench/text";
import { AgentWorkApproval } from "./AgentWorkApproval";
import { DeliveryContent } from "./AgentWorkMessage";
import { AgentTaskStatus, agentTaskHref, agentWorkHref, eligibleInput, workError } from "./shared";

function TaskAssignments({ session, task }: { session: string; task: AgentWorkTask }) {
  const { t } = useTranslation();
  const owner = task.squad_run!;
  const query = useSquadRun(session, owner.run_id);
  const step = query.data?.steps.find((step) => step.task_id === task.id && step.stage === owner.stage);
  if (!query.data || !step)
    return (
      <>
        <dt>{t(task.mode === "review" ? "teamSquads.roles.reviewer" : "teamSquads.roles.executor")}</dt>
        <dd>{task.agent_name}</dd>
      </>
    );
  const review =
    step.result_sha256 &&
    step.result_sha256 === task.delivery_sha256 &&
    query.data.steps.find(
      (candidate) =>
        candidate.predecessor_id === step.task_id &&
        candidate.predecessor_sha256 === step.result_sha256 &&
        (candidate.stage === "review" || candidate.stage === "review-rework"),
    );
  return (
    <>
      <RunAssignments run={query.data} />
      {reviewedPatchTask(query.data) === task.id && step.result_sha256 === task.delivery_sha256 && (
        <>
          <dt>{t("squadRun.reviewedPatch")}</dt>
          <dd>{t("squadRun.exportInstruction")}</dd>
        </>
      )}
      {review && (
        <>
          <dt>{t("agentWork.reviewHandoff")}</dt>
          <dd>
            <a href={agentWorkHref(review.task_id)}>
              {review.verdict ? t(`squadRun.verdict.${review.verdict}`) : t("agentWork.openReview")}
            </a>
          </dd>
        </>
      )}
    </>
  );
}

export function AgentWorkDetail({
  session,
  id,
  tasks,
  returnToWaiting = false,
}: {
  session: string;
  id: string;
  tasks: AgentWorkSummary[];
  returnToWaiting?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const work = useWork();
  const result = useAgentWorkTask(session, id);
  const pinned = work?.isRecordPinned("task", id) ?? false;
  const taskTitle = result.data?.title ?? tasks.find((entry) => entry.id === id)?.title ?? null;

  useEffect(() => {
    if (!work) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== "p" || !canNavigateWork(event)) return;
      event.preventDefault();
      work.toggleRecordPin("task", id, taskTitle);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [id, taskTitle, work]);

  if (result.isPending) return <Empty>{t("common.loading")}</Empty>;
  const task = result.data;
  if (!task)
    return (
      <div className="work-pin-missing">
        <EmptyState
          title={t("agentWork.errors.loadTask")}
          action={{ label: t("agentWork.showAll"), href: agentWorkHref() }}
        />
        {work && pinned && (
          <Button unstyled className="button" aria-keyshortcuts="p" onClick={() => work.toggleRecordPin("task", id)}>
            {t("workPeek.unpin")}
          </Button>
        )}
      </div>
    );
  const inputTitle = tasks.find((entry) => entry.id === task.predecessor_id)?.title;
  const canManage = canManageAgentWork(task);
  const canHandoff = task.delivery && task.mode !== "review" && eligibleInput(task);
  const resultsOrigin = readResultsTaskOrigin(id, session);
  return (
    <div className="page-body agent-work-body">
      <header className="agent-work-heading">
        <nav className="resource-path" aria-label={t("navigation.resourcePath")}>
          {resultsOrigin ? (
            <a
              className="resource-path-hop"
              href={resultsOrigin.returnHref}
              onClick={(event) => {
                if (
                  event.defaultPrevented ||
                  event.button !== 0 ||
                  event.metaKey ||
                  event.ctrlKey ||
                  event.shiftKey ||
                  event.altKey
                )
                  return;
                event.preventDefault();
                returnToResults(resultsOrigin);
              }}
            >
              {t("spaces.entries.results")}
            </a>
          ) : (
            <a className="resource-path-hop" href={agentWorkHref(returnToWaiting ? "waiting" : "")}>
              {t(returnToWaiting ? "agentWork.waiting" : "agentWork.all")}
            </a>
          )}
          <Chevron />
          {task.predecessor_id && (
            <>
              <a
                className="resource-path-hop"
                href={agentTaskHref(task.predecessor_id, returnToWaiting)}
                title={inputTitle}
              >
                {inputTitle || t("agentWork.openInput")}
              </a>
              <Chevron />
            </>
          )}
          <h3 className="resource-path-current" aria-current="page" title={task.title}>
            {task.title}
          </h3>
        </nav>
        <p role="status">
          <AgentTaskStatus info={describeAgentTask(t, task)} />
        </p>
        {work && (
          <Button
            unstyled
            className="button"
            aria-pressed={pinned}
            aria-keyshortcuts="p"
            onClick={() => work.toggleRecordPin("task", task.id, task.title)}
          >
            {t(pinned ? "workPeek.unpin" : "workPeek.pin")}
          </Button>
        )}
        {task.squad_run && (
          <a className="button" href={squadRunHref(task.squad_run.run_id)}>
            {t("squadRun.openRun")}
          </a>
        )}
      </header>
      <dl className="facts">
        {task.squad_run ? (
          <TaskAssignments session={session} task={task} />
        ) : (
          <>
            <dt>{t("agentWork.agent")}</dt>
            <dd>{task.agent_name}</dd>
          </>
        )}
        <dt>{t("agentWork.taskType")}</dt>
        <dd>{t(`agentWork.mode.${task.mode}`)}</dd>
        {task.predecessor_id && (
          <>
            <dt>{t("agentWork.inputDelivery")}</dt>
            <dd>
              <a href={agentTaskHref(task.predecessor_id, returnToWaiting)} className="text-link">
                {inputTitle || t("agentWork.openInput")}
              </a>
            </dd>
          </>
        )}
        <dt>{t("agentWork.updated")}</dt>
        <dd>{timeText(i18n.language, task.updated_at, true)}</dd>
      </dl>
      {(task.base_revision || task.checkout || task.predecessor_sha256) && (
        <TechnicalDetails>
          <dl className="facts">
            {task.checkout && (
              <>
                <dt>{t("agentWork.checkout")}</dt>
                <dd className="mono">{task.checkout}</dd>
              </>
            )}
            {task.base_revision && (
              <>
                <dt>{t("agentWork.baseRevision")}</dt>
                <dd className="mono">{task.base_revision}</dd>
              </>
            )}
            {task.predecessor_sha256 && (
              <>
                <dt>{t("agentWork.inputDigest")}</dt>
                <dd className="mono">{task.predecessor_sha256}</dd>
              </>
            )}
          </dl>
        </TechnicalDetails>
      )}
      {task.error && (
        <p className="project-entry-status" role="alert">
          {workError(t, task.error, "run")}
        </p>
      )}
      {canManage && (task.status === "failed" || task.status === "interrupted") && (
        <AgentWorkRetry session={session} task={task} />
      )}
      {task.instructions && (
        <section className="agent-work-section">
          <h4>{t("agentWork.instructions")}</h4>
          <p>{task.instructions}</p>
        </section>
      )}
      {task.criteria && (
        <section className="agent-work-section">
          <h4>{t("agentWork.criteria")}</h4>
          <p>{task.criteria}</p>
        </section>
      )}
      {task.delivery && (
        <section className="agent-work-section">
          <h4>{t("agentWork.delivery")}</h4>
          <DeliveryContent delivery={task.delivery} />
          {task.delivery_sha256 && (
            <TechnicalDetails>
              <dl className="facts">
                <dt>{t("agentWork.deliveryDigest")}</dt>
                <dd className="mono">{task.delivery_sha256}</dd>
              </dl>
            </TechnicalDetails>
          )}
          {canHandoff && (
            <div className="project-entry-buttons">
              <a className="button" href={agentWorkHref("new/delivery/" + task.id)}>
                {t("agentWork.assignReview")}
              </a>
            </div>
          )}
        </section>
      )}
      {task.review && (
        <section className="agent-work-section">
          <h4>{t("agentWork.humanDecision")}</h4>
          <dl className="facts">
            <dt>{t(`agentWork.decision.${task.review.decision}`)}</dt>
            <dd>{timeText(i18n.language, task.review.reviewed_at, true)}</dd>
            <dt>{t("agentWork.reason")}</dt>
            <dd>{task.review.reason}</dd>
          </dl>
        </section>
      )}
      {canManage && task.status === "delivered" && task.delivery && task.delivery_sha256 && (
        <AgentWorkReview key={task.delivery_sha256} session={session} task={task} digest={task.delivery_sha256} />
      )}
    </div>
  );
}

function AgentWorkRetry({ session, task }: { session: string; task: AgentWorkTask }) {
  const { t } = useTranslation();
  const actions = useAgentWorkActions(session);
  const [request] = useState(() => ({ task_id: task.id, action_id: crypto.randomUUID() }));
  const [approval, setApproval] = useState<AgentWorkRetryPreview | null>(null);
  const [failure, setFailure] = useState("");
  const [pending, setPending] = useState(false);
  const busy = useRef(false);

  async function advance() {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setFailure("");
    try {
      if (approval) await actions.retry(request, approval);
      else setApproval(await actions.retryPreview(request));
    } catch (error) {
      setFailure(workError(t, error, approval ? "start" : "preview"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  return (
    <section className="agent-work-section">
      {failure && (
        <p className="project-entry-status" role="alert">
          {failure}
        </p>
      )}
      {approval ? (
        <AgentWorkApproval
          approval={approval}
          checkout={task.checkout}
          generation={approval.generation}
          pending={pending}
          onBack={() => {
            setApproval(null);
            setFailure("");
          }}
          onStart={advance}
        />
      ) : (
        <div className="project-entry-buttons">
          <Button unstyled className="button" disabled={pending} onClick={() => void advance()}>
            {t(pending ? "common.loading" : "agentWork.retryTask")}
          </Button>
        </div>
      )}
    </section>
  );
}

function AgentWorkReview({ session, task, digest }: { session: string; task: AgentWorkTask; digest: string }) {
  const { t } = useTranslation();
  const actions = useAgentWorkActions(session);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const busy = useRef(false);
  const previous = useRef<{ decision: AgentWorkDecision; reason: string; id: string }>(null);

  async function decide(decision: AgentWorkDecision) {
    const clean = reason.trim();
    if (busy.current || !clean) return;
    if (previous.current?.decision !== decision || previous.current.reason !== clean)
      previous.current = { decision, reason: clean, id: crypto.randomUUID() };
    busy.current = true;
    setPending(true);
    setError("");
    try {
      await actions.review({
        task_id: task.id,
        action_id: previous.current.id,
        delivery_sha256: digest,
        decision,
        reason: clean,
      });
    } catch (cause) {
      setError(workError(t, cause, "review"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }
  return (
    <section className="project-entry-form decision" aria-label={t("agentWork.humanDecision")}>
      <label>
        {t("agentWork.reason")}
        <textarea
          rows={2}
          maxLength={2000}
          value={reason}
          onChange={(event) => {
            setReason(event.target.value);
            setError("");
          }}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="project-entry-buttons">
        <Button
          unstyled
          className="button primary"
          disabled={pending || !reason.trim()}
          onClick={() => void decide("accept")}
        >
          {t("agentWork.accept")}
        </Button>
        <Button unstyled className="button" disabled={pending || !reason.trim()} onClick={() => void decide("return")}>
          {t("agentWork.return")}
        </Button>
      </div>
    </section>
  );
}
