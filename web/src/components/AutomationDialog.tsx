import { Button } from "../ui/Button";
import { useId, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import {
  useApproveAutomation,
  useAutomationTemplates,
  useProposeAutomation,
  type AutomationApproval,
  type AutomationDraft,
  type AutomationInput,
  type AutomationReview,
  type AutomationTemplateId,
} from "../api/automation";
import { AutomationEditor } from "./AutomationEditor";
import { ApiError } from "../api/client";

export const AUTOMATION_TEMPLATES: AutomationTemplateId[] = ["lean-reuse", "observe"];

export function automationDescription(review: AutomationReview, field: "name" | "summary") {
  if (review.template === "lean-reuse" && review.model_rounds > 0)
    return review.on_device ? "automation.localRouteName" : "automation.modelSearch";
  return `automation.templates.${review.template}.${field}`;
}

export function automationError(t: TFunction, error: unknown) {
  const code = error instanceof ApiError ? (error.code ?? error.message) : "";
  return t(`automation.errors.${code.replace(/^automation\./, "")}`, {
    defaultValue: t("automation.errors.unavailable"),
  });
}

/** #94: the two template cards, used in the empty Automation page and the dialog's first step. */
export function AutomationTemplateCards({
  onChoose,
  primaryAction,
}: {
  onChoose: (template: AutomationTemplateId | "blank") => void;
  primaryAction?: ReactNode;
}) {
  const { t } = useTranslation();
  const actions = (
    <div className="choices">
      {primaryAction}
      <Button unstyled type="button" className="button" onClick={() => onChoose("blank")}>
        {t("automation.blank")}
      </Button>
    </div>
  );
  return (
    <>
      {primaryAction && actions}
      <ul className="automation-templates" aria-label={t("automation.chooseTemplate")}>
        {AUTOMATION_TEMPLATES.map((template) => (
          <li key={template}>
            <Button unstyled type="button" className="automation-template" onClick={() => onChoose(template)}>
              <strong>{t(`automation.templates.${template}.name`)}</strong>
              <span>{t(`automation.templates.${template}.summary`)}</span>
              <span>{t(`automation.templates.${template}.when`)}</span>
              <span className="automation-template-needs">{t(`automation.templates.${template}.needs`)}</span>
            </Button>
          </li>
        ))}
      </ul>
      {!primaryAction && actions}
    </>
  );
}

type Step = "template" | "claim" | "edit" | "review";

function editable(rule: AutomationReview): AutomationDraft {
  return {
    template: rule.template,
    claim_id: rule.claim_id,
    priority: rule.priority,
    max_rounds: rule.max_rounds ?? undefined,
    proof_max_attempts: rule.proof_max_attempts,
    proof_timeout_seconds: rule.proof_timeout_seconds,
  };
}

export function AutomationDialog({
  session,
  template: initialTemplate,
  proposal,
  onApproved,
  onProofTask,
  onClose,
}: {
  session: string;
  template?: AutomationTemplateId | "blank";
  proposal?: AutomationReview;
  onApproved: (result: AutomationApproval) => void;
  onProofTask: (claim: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const dialog = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLElement | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const titleId = useId();
  const [template, setTemplate] = useState(initialTemplate);
  const [draft, setDraft] = useState<AutomationDraft>({ claim_id: "", template: "" });
  const [input, setInput] = useState<AutomationInput | null>(null);
  const [step, setStep] = useState<Step>(
    proposal ? "review" : initialTemplate === "blank" ? "edit" : initialTemplate ? "claim" : "template",
  );
  const [review, setReview] = useState<AutomationReview | undefined>(proposal);
  const [reason, setReason] = useState(() => t("automation.reasonDefault"));
  const [failure, setFailure] = useState("");
  const choices = useAutomationTemplates(session, step === "claim" || step === "edit");
  const propose = useProposeAutomation(session);
  const approve = useApproveAutomation(session);
  const busy = propose.isPending || approve.isPending;
  const claims = choices.data?.templates.find((entry) => entry.id === template)?.claims ?? [];

  useLayoutEffect(() => {
    if (dialog.current && !dialog.current.open) {
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
      dialog.current.showModal();
    }
    heading.current?.focus();
  }, [step]);

  function go(next: Step) {
    setFailure("");
    setStep(next);
  }

  function edit(next: AutomationDraft) {
    setDraft(next);
    setInput(null);
    setReview(undefined);
    go("edit");
  }

  const canGoBack = step === "edit" || (step === "claim" && !initialTemplate);
  const previous = step === "edit" && template && template !== "blank" ? "claim" : "template";
  const editableReview = step === "review" && review && !review.model_rounds ? review : null;
  const canApprove =
    step === "review" && review && !review.stopped && !review.approved && !review.requires_connection_review;
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    setFailure("");
    try {
      if (step === "edit" && input && choices.isSuccess) {
        const saved = await propose.mutateAsync(input);
        setReview(saved);
        setReason(t("automation.reasonDefault"));
        go("review");
        return;
      }
      if (!canApprove || !review || !reason.trim()) return;
      const result = await approve.mutateAsync({
        policy_id: review.policy_id,
        fingerprint: review.fingerprint,
        reason: reason.trim(),
      });
      onApproved(result);
      dialog.current?.close();
    } catch (error) {
      setFailure(automationError(t, error));
    }
  }

  const title = {
    template: "automation.chooseTemplate",
    claim: "automation.chooseClaim",
    edit: "automation.configure",
    review: "automation.review",
  }[step];
  return (
    <dialog
      ref={dialog}
      className="project-entry automation-dialog"
      aria-labelledby={titleId}
      onClose={() => {
        onClose();
        if (opener.current?.isConnected) opener.current.focus({ preventScroll: true });
      }}
      onCancel={(event) => {
        if (busy) event.preventDefault();
      }}
    >
      <header className="project-entry-head">
        <h2 ref={heading} id={titleId} tabIndex={-1}>
          {t(title)}
        </h2>
      </header>
      <form className="project-entry-body project-entry-form" onSubmit={(event) => void submit(event)}>
        {step === "template" && (
          <AutomationTemplateCards
            onChoose={(chosen) => {
              setTemplate(chosen);
              if (chosen === "blank") edit({ claim_id: "", template: "" });
              else go("claim");
            }}
          />
        )}
        {step === "claim" && template && template !== "blank" && (
          <>
            <p className="project-entry-note">{t(`automation.templates.${template}.summary`)}</p>
            {choices.isPending ? (
              <p role="status">{t("common.loading")}</p>
            ) : choices.isError ? (
              <p role="alert">{automationError(t, choices.error)}</p>
            ) : claims.length === 0 ? (
              <p className="project-entry-note">{t("automation.noClaims")}</p>
            ) : (
              <ul className="automation-claims" aria-label={t("automation.chooseClaim")}>
                {claims.map((claim) => (
                  <li key={claim.claim_id}>
                    <Button
                      unstyled
                      type="button"
                      className="automation-claim"
                      disabled={Boolean(claim.missing) || busy}
                      onClick={() => edit({ claim_id: claim.claim_id, template })}
                    >
                      <strong>{claim.title || t("sidebar.untitled")}</strong>
                      {claim.missing && <span>{t(`automation.missing.${claim.missing}`)}</span>}
                    </Button>
                    {claim.local_routes && (
                      <Button
                        unstyled
                        type="button"
                        className="button"
                        disabled={busy}
                        onClick={() => onProofTask(claim.claim_id)}
                      >
                        {t("automation.configureLocalRoutes", { claim: claim.title || t("sidebar.untitled") })}
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </>
        )}
        {step === "edit" &&
          (choices.isPending ? (
            <p role="status">{t("common.loading")}</p>
          ) : choices.isError ? (
            <p role="alert">{automationError(t, choices.error)}</p>
          ) : choices.data.templates.every((entry) => entry.claims.length === 0) ? (
            <p>{t("automation.noClaims")}</p>
          ) : (
            <AutomationEditor templates={choices.data} initial={draft} busy={busy} onChange={setInput} />
          ))}
        {step === "review" && review && (
          <>
            <p className="project-entry-note" role="status">
              {t(
                review.stopped
                  ? "automation.errors.stopped"
                  : review.approved
                    ? "automation.run.already"
                    : "automation.reviewIntro",
              )}
            </p>
            <dl className="facts automation-facts">
              <dt>{t("automation.fields.claim")}</dt>
              <dd>{review.claim_title || t("sidebar.untitled")}</dd>
              {review.statement && (
                <>
                  <dt>{t("automation.editor.statement")}</dt>
                  <dd>{review.statement}</dd>
                </>
              )}
              <dt>{t("automation.fields.what")}</dt>
              <dd>{t(automationDescription(review, "summary"))}</dd>
              <dt>{t("automation.fields.when")}</dt>
              <dd>{t(`automation.templates.${review.template}.when`)}</dd>
              <dt>{t("automation.fields.actions")}</dt>
              <dd>
                {review.route_parallelism
                  ? t("proofTask.routeSummary", { width: review.route_parallelism, stall: review.route_stall_limit })
                  : review.template === "proof"
                    ? t("automation.actionsProof")
                    : t(review.template === "lean-reuse" ? "automation.actionsLean" : "automation.actionsObserve")}
              </dd>
              {review.template === "proof" && review.max_rounds != null && (
                <>
                  <dt>{t("automation.fields.rounds")}</dt>
                  <dd>{t("automation.proofRounds", { count: review.max_rounds })}</dd>
                </>
              )}
              <dt>{t("automation.connection")}</dt>
              <dd>
                {t(
                  !review.model_rounds
                    ? "automation.noConnection"
                    : review.on_device
                      ? "automation.onDevice"
                      : "automation.publicModel",
                )}
              </dd>
              <dt>{t("automation.fields.models")}</dt>
              <dd>
                {review.model_rounds
                  ? t(review.route_parallelism ? "automation.sharedCalls" : "automation.modelRounds", {
                      count: review.model_rounds,
                    })
                  : t("automation.modelsNone")}
              </dd>
              {review.priority != null && (
                <>
                  <dt>{t("automation.editor.priority")}</dt>
                  <dd>{review.priority}</dd>
                </>
              )}
              {review.template === "proof" && review.proof_max_attempts != null && (
                <>
                  <dt>{t("automation.editor.attempts")}</dt>
                  <dd>{review.proof_max_attempts}</dd>
                  <dt>{t("automation.editor.timeout")}</dt>
                  <dd>{review.proof_timeout_seconds}</dd>
                </>
              )}
              {review.budget_seconds != null && (
                <>
                  <dt>{t("automation.fields.budget")}</dt>
                  <dd>
                    {review.budget_seconds
                      ? t("automation.budgetSeconds", { count: review.budget_seconds })
                      : t(review.template === "lean-reuse" ? "automation.leanBudget" : "automation.budgetNone")}
                  </dd>
                </>
              )}
            </dl>
            <FrozenScope review={review} />
            {canApprove && (
              <label>
                {t("automation.reason")}
                <textarea
                  value={reason}
                  rows={2}
                  maxLength={2000}
                  required
                  disabled={busy}
                  onChange={(event) => setReason(event.target.value)}
                />
              </label>
            )}
          </>
        )}
        {failure && (
          <p role="alert" className="project-entry-status">
            {failure}
          </p>
        )}
        <footer className="choices automation-footer">
          {(canGoBack || editableReview) && (
            <Button
              unstyled
              type="button"
              className="button"
              disabled={busy}
              onClick={() => (editableReview ? edit(editable(editableReview)) : go(previous))}
            >
              {t(editableReview ? "automation.edit" : "teamAgents.back")}
            </Button>
          )}
          <Button unstyled type="button" className="button" disabled={busy} onClick={() => dialog.current?.close()}>
            {t("common.cancel")}
          </Button>
          {(step === "edit" || canApprove) && (
            <Button
              unstyled
              key={step}
              type="submit"
              className="button primary"
              disabled={busy || (step === "edit" ? !input || !choices.isSuccess : !reason.trim())}
            >
              {t(
                step === "edit"
                  ? "automation.saveReview"
                  : approve.isPending
                    ? "automation.approving"
                    : "automation.approve",
              )}
            </Button>
          )}
        </footer>
      </form>
    </dialog>
  );
}

export function FrozenScope({ review }: { review: AutomationReview }) {
  const { t } = useTranslation();
  return (
    <details className="automation-scope">
      <summary>{t("automation.basis")}</summary>
      <dl className="facts">
        {(
          [
            ["claim", review.claim_id],
            ["packet", review.packet_id],
            ["packetHash", review.packet_sha256],
            ["contractHash", review.contract_sha256],
            ["leanId", review.lean_statement_id],
            ["leanHash", review.lean_statement_sha256],
            ["fingerprint", review.fingerprint],
          ] as const
        ).map(
          ([label, value]) =>
            value && (
              <div key={label}>
                <dt>{t(`automation.identity.${label}`)}</dt>
                <dd>
                  <code>{value}</code>
                </dd>
              </div>
            ),
        )}
      </dl>
    </details>
  );
}
