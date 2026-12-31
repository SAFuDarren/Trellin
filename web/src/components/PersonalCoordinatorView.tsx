// SPDX-License-Identifier: Apache-2.0
import { useState } from "react";
import { useTranslation } from "react-i18next";
import {
  useCoordinatorActions,
  useCoordinatorPlans,
  type CoordinatorPlan,
  type CoordinatorStep,
  type CoordinatorStepStatus,
} from "../api/coordinator";
import { Badge, type BadgeTone } from "../ui/Badge";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { Field } from "../ui/Field";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { timeText } from "../workbench/text";
import "../styles/personal-coordinator.css";

function stepTone(status: CoordinatorStepStatus): BadgeTone {
  if (status === "completed") return "ok";
  if (status === "running") return "accent";
  if (status === "needs_approval") return "review";
  if (status === "failed") return "bad";
  return "neutral";
}

function planTone(status: string): BadgeTone {
  if (status === "completed") return "ok";
  if (status === "running") return "accent";
  if (status === "awaiting_approval") return "review";
  if (status === "attention_needed") return "bad";
  return "neutral";
}

export function PersonalCoordinatorView({ session, threadId }: { session: string; threadId?: string }) {
  const { t, i18n } = useTranslation();
  const plansQuery = useCoordinatorPlans(session, threadId);
  const { createPlan, approvePlan, updateStep } = useCoordinatorActions(session);

  const [directive, setDirective] = useState("");
  const [claimTitle, setClaimTitle] = useState("");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [errorText, setErrorText] = useState<string | null>(null);

  const submitDirective = () => {
    if (!directive.trim()) {
      setErrorText(t("coordinator.errors.directiveRequired"));
      return;
    }
    setErrorText(null);
    createPlan.mutate(
      {
        directive: directive.trim(),
        thread_id: threadId,
        claim_title: claimTitle.trim() || undefined,
      },
      {
        onSuccess: () => {
          setDirective("");
          setClaimTitle("");
        },
        onError: () => setErrorText(t("coordinator.errors.createFailed")),
      },
    );
  };

  const handleApprove = (plan: CoordinatorPlan, stepId?: string) => {
    setErrorText(null);
    const planAnswers: Record<string, string> = {};
    for (const item of plan.clarifications) {
      const key = `${plan.id}:${item.id}`;
      if (answers[key]?.trim()) planAnswers[item.id] = answers[key]!.trim();
    }
    approvePlan.mutate(
      {
        plan_id: plan.id,
        revision: plan.revision,
        step_id: stepId,
        clarification_answers: Object.keys(planAnswers).length ? planAnswers : undefined,
      },
      { onError: () => setErrorText(t("coordinator.errors.updateFailed")) },
    );
  };

  const handleStepAction = (
    plan: CoordinatorPlan,
    step: CoordinatorStep,
    action: "complete" | "fail" | "retry" | "cancel",
  ) => {
    setErrorText(null);
    updateStep.mutate(
      {
        plan_id: plan.id,
        step_id: step.id,
        action,
        revision: plan.revision,
        result_summary:
          action === "complete"
            ? t("coordinator.defaultCompleteSummary", { agent: step.assigned_agent_name, step: step.title })
            : undefined,
        error_message: action === "fail" ? t("coordinator.defaultFailureMessage") : undefined,
      },
      { onError: () => setErrorText(t("coordinator.errors.updateFailed")) },
    );
  };

  if (plansQuery.isPending) {
    return (
      <LoadingRegion label={t("coordinator.loading")}>
        <PlaceholderBar width="60%" />
        <PlaceholderBar width="85%" />
      </LoadingRegion>
    );
  }

  if (plansQuery.isError) {
    return <LoadError message={t("coordinator.errors.loadFailed")} onRetry={() => plansQuery.refetch()} />;
  }

  const plans = plansQuery.data?.plans ?? [];

  return (
    <div className="coord-shell">
      <section className="coord-composer" aria-label={t("coordinator.composer.heading")}>
        <h3 className="coord-title">{t("coordinator.composer.heading")}</h3>
        <p className="coord-meta">{t("coordinator.subtitle")}</p>
        <Field label={t("coordinator.composer.directiveLabel")} hint={t("coordinator.composer.directiveHint")}>
          {(props) => (
            <textarea
              {...props}
              rows={3}
              maxLength={2000}
              placeholder={t("coordinator.composer.directivePlaceholder")}
              value={directive}
              onChange={(event) => {
                setDirective(event.target.value);
                setErrorText(null);
              }}
            />
          )}
        </Field>
        <Field label={t("coordinator.composer.claimTitleLabel")}>
          {(props) => (
            <input
              {...props}
              type="text"
              maxLength={200}
              placeholder={t("coordinator.composer.claimTitlePlaceholder")}
              value={claimTitle}
              onChange={(event) => setClaimTitle(event.target.value)}
            />
          )}
        </Field>
        {errorText ? (
          <p className="coord-meta" role="alert">
            {errorText}
          </p>
        ) : null}
        <div className="coord-actions">
          <Button size="compact" variant="primary" disabled={createPlan.isPending} onClick={submitDirective}>
            {t("coordinator.actions.planWork")}
          </Button>
          <a className="coord-link" href="#chat/preferences">
            {t("coordinator.links.preferences")}
          </a>
          <a className="coord-link" href="#progress/notifications">
            {t("coordinator.links.notifications")}
          </a>
        </div>
      </section>

      {plans.length === 0 ? (
        <EmptyState title={t("coordinator.empty.title")} reason={t("coordinator.empty.reason")} />
      ) : (
        <ul className="coord-list">
          {plans.map((plan) => (
            <li key={plan.id} className="coord-plan-card">
              <div className="coord-plan-head">
                <div>
                  <div className="coord-badges">
                    <Badge tone={planTone(plan.status)}>
                      {t(`coordinator.planStatus.${plan.status}`, { defaultValue: plan.status })}
                    </Badge>
                    {plan.claim_title ? <Badge tone="neutral">{plan.claim_title}</Badge> : null}
                  </div>
                  <p className="coord-directive">{plan.directive}</p>
                </div>
                <div className="coord-actions">
                  {plan.status === "awaiting_approval" ? (
                    <Button
                      size="compact"
                      variant="primary"
                      disabled={approvePlan.isPending}
                      onClick={() => handleApprove(plan)}
                    >
                      {t("coordinator.actions.approvePlan")}
                    </Button>
                  ) : null}
                  <a className="coord-link" href={plan.origin_href}>
                    {t("coordinator.links.originConversation")}
                  </a>
                </div>
              </div>

              {plan.applied_preferences.length > 0 ? (
                <div className="coord-meta">
                  <span>{t("coordinator.appliedPreferencesLabel")}</span>
                  {plan.applied_preferences.map((pref) => (
                    <Badge key={pref.id} tone="neutral">
                      {pref.title}
                    </Badge>
                  ))}
                </div>
              ) : null}

              {plan.clarifications.length > 0 ? (
                <div className="coord-clarification">
                  <strong>{t("coordinator.clarificationsHeading")}</strong>
                  {plan.clarifications.map((item) => {
                    const key = `${plan.id}:${item.id}`;
                    return item.resolved ? (
                      <p key={item.id} className="coord-meta">
                        {item.question} — {item.answer}
                      </p>
                    ) : (
                      <Field key={item.id} label={item.question}>
                        {(props) => (
                          <input
                            {...props}
                            type="text"
                            value={answers[key] ?? ""}
                            onChange={(event) => setAnswers((prev) => ({ ...prev, [key]: event.target.value }))}
                          />
                        )}
                      </Field>
                    );
                  })}
                </div>
              ) : null}

              <ol className="coord-list">
                {plan.steps.map((step) => (
                  <li key={step.id} className="coord-step">
                    <div className="coord-step-top">
                      <div className="coord-badges">
                        <strong>
                          {step.order}. {step.title}
                        </strong>
                        <Badge tone={stepTone(step.status)}>
                          {t(`coordinator.stepStatus.${step.status}`, { defaultValue: step.status })}
                        </Badge>
                        <Badge tone="neutral">{step.assigned_agent_name}</Badge>
                      </div>
                      <div className="coord-actions">
                        {step.status === "needs_approval" ? (
                          <Button
                            size="compact"
                            variant="primary"
                            disabled={approvePlan.isPending}
                            onClick={() => handleApprove(plan, step.id)}
                          >
                            {t("coordinator.actions.approveStep")}
                          </Button>
                        ) : null}
                        {step.status === "running" ? (
                          <>
                            <Button
                              size="compact"
                              variant="primary"
                              disabled={updateStep.isPending}
                              onClick={() => handleStepAction(plan, step, "complete")}
                            >
                              {t("coordinator.actions.markComplete")}
                            </Button>
                            <Button
                              size="compact"
                              variant="ghost"
                              disabled={updateStep.isPending}
                              onClick={() => handleStepAction(plan, step, "fail")}
                            >
                              {t("coordinator.actions.reportFailure")}
                            </Button>
                            <Button
                              size="compact"
                              variant="ghost"
                              disabled={updateStep.isPending}
                              onClick={() => handleStepAction(plan, step, "cancel")}
                            >
                              {t("coordinator.actions.cancelStep")}
                            </Button>
                          </>
                        ) : null}
                        {step.status === "failed" || step.status === "cancelled" ? (
                          <Button
                            size="compact"
                            variant="primary"
                            disabled={updateStep.isPending}
                            onClick={() => handleStepAction(plan, step, "retry")}
                          >
                            {t("coordinator.actions.retryStep")}
                          </Button>
                        ) : null}
                      </div>
                    </div>

                    {step.waiting_reason ? <p className="coord-meta">{step.waiting_reason}</p> : null}
                    {step.error_message ? (
                      <p className="coord-meta" role="alert">
                        {step.error_message}
                      </p>
                    ) : null}
                    {step.result_summary ? (
                      <div className="coord-meta">
                        <span>{step.result_summary}</span>
                        <a className="coord-link" href={step.result_href}>
                          {t("coordinator.links.openResult")}
                        </a>
                      </div>
                    ) : null}
                  </li>
                ))}
              </ol>

              <div className="coord-meta">
                <span>
                  {t("coordinator.nextActionLabel", {
                    action: t(`coordinator.nextActions.${plan.next_action}`, { defaultValue: plan.next_action }),
                  })}
                </span>
                {plan.linked_notification_ids.length > 0 ? (
                  <a className="coord-link" href="#progress/notifications">
                    {t("coordinator.links.linkedNotifications", { count: plan.linked_notification_ids.length })}
                  </a>
                ) : null}
              </div>

              {plan.reports.length > 0 ? (
                <ul className="coord-reports">
                  {plan.reports.slice(-4).map((rep) => (
                    <li key={rep.id}>
                      {rep.message} ({timeText(i18n.language, rep.created_at, true)})
                    </li>
                  ))}
                </ul>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
