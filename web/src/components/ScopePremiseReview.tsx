import { Button } from "../ui/Button";
import { useState, type ReactNode } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { ApiError } from "../api/client";
import { useLearningGraph } from "../api/sections";
import { useScopePremise, type PremiseChoice, type PremiseSelection, type ResultsScope } from "../api/workResults";
import { squadRunHref, workbenchHref } from "../shell/route";
import { TechnicalDetails } from "./TechnicalDetails";

export function resultReasonLabel(t: TFunction, reason: string) {
  return t(`workResults.reasons.${reason}`, { defaultValue: t("workResults.reasons.unknown") });
}

export function WorkResultFault({ error, retry, fallback }: { error: unknown; retry?: () => void; fallback: string }) {
  const { t } = useTranslation();
  const apiError = error instanceof ApiError ? error : null;
  const code = apiError?.code ?? apiError?.message;
  const fallbackKey = `workResults.errors.${apiError?.status === 404 ? "missing" : apiError?.status === 403 ? "forbidden" : fallback}`;
  return (
    <div className="work-results-fault">
      <p role="alert">{code ? t(`workResults.errors.${code}`, { defaultValue: t(fallbackKey) }) : t(fallbackKey)}</p>
      {retry && (
        <Button unstyled type="button" className="button" onClick={retry}>
          {t("workResults.retry")}
        </Button>
      )}
    </div>
  );
}

export type LocatePlacement = (claim: string, verify: () => Promise<boolean>, pending: boolean) => ReactNode;

export function ScopePremiseReview({
  selected,
  locateRevision,
  ...scope
}: ResultsScope & { selected: PremiseSelection; locateRevision?: LocatePlacement }) {
  const { t } = useTranslation();
  const { preview, mutation } = useScopePremise(scope, selected);
  const [reason, setReason] = useState("");
  const current = preview.data;
  const decision = current?.decision ?? mutation.data;
  const proposal = decision?.basis ?? current?.proposal;
  const revisedClaim = decision?.revised_claim_id;
  async function verifyRevision() {
    const fresh = await preview.refetch();
    const recorded = fresh.data?.decision;
    return Boolean(
      fresh.isSuccess &&
        !fresh.data?.run?.archived_workspace_id &&
        recorded?.condition_id === decision?.condition_id &&
        recorded?.revised_claim_id === revisedClaim,
    );
  }

  const target = proposal?.target;
  const graph = useLearningGraph(scope.session, scope.workspace ?? "", target?.claim_id ?? null);
  const original = target && graph.data?.claim.id === target.claim_id ? graph.data : null;
  const originalStatement = original?.nodes?.find((node) => node.id === target?.node_id)?.statement;
  if (preview.isError)
    return <WorkResultFault error={preview.error} fallback="preview" retry={() => void preview.refetch()} />;
  if (!current)
    return selected.acceptingReview ? (
      <p role="status">{t(preview.isPending ? "common.loading" : "workResults.unavailable")}</p>
    ) : null;
  if (!proposal && current.placement.reason === "structured_scope_premise_required") {
    return selected.acceptingReview ? <p>{t("squadRun.premiseAbstained")}</p> : null;
  }
  const currentFrame = original?.claim.premise_review?.frame_sha256;
  const frameMatches = selected.approvedTarget
    ? currentFrame === selected.approvedTarget.frame_sha256
    : !currentFrame || currentFrame === target?.frame_sha256;
  const fresh = Boolean(
    current.proposal && original && frameMatches && !decision && !preview.isFetching && mutation.isIdle,
  );
  const review = (choice: PremiseChoice) => {
    if (fresh && reason.trim()) mutation.mutate({ candidate: current, choice, reason: reason.trim() });
  };
  function refresh() {
    mutation.reset();
    void preview.refetch();
  }
  return (
    <section className="work-results-subsection" aria-label={t("workResults.premise.title")}>
      <h5>{t("workResults.premise.title")}</h5>
      {proposal && target && (
        <>
          <p className="work-results-statement">{proposal.statement.wording}</p>
          <p>
            {t("workResults.premise.original")}{" "}
            <a href={workbenchHref({ claimId: target.claim_id, nodeId: target.node_id })}>
              {original?.claim.title || t("workResults.premise.openOriginal")}
            </a>
          </p>
          {originalStatement && <p>{originalStatement}</p>}
          {original && !frameMatches && !decision && (
            <p role="status">{t("workResults.reasons.scope_premise_changed")}</p>
          )}
          {graph.isError && !decision && (
            <WorkResultFault error={graph.error} fallback="detail" retry={() => void graph.refetch()} />
          )}
          <p>{proposal.statement.question}</p>
          <p>{proposal.statement.impact}</p>
          {!selected.acceptingReview && (
            <a href={squadRunHref(proposal.basis.run_id)}>{t("workResults.premise.reviewSource")}</a>
          )}
          <TechnicalDetails>
            <pre className="code-block">{proposal.statement.lean}</pre>
          </TechnicalDetails>
        </>
      )}
      {decision && (
        <div role="status">
          <p>{t(decision.decision === "revise" ? "workResults.premise.revised" : "workResults.premise.dismissed")}</p>
          <p>{decision.reason}</p>
          {revisedClaim &&
            ((!current.run?.archived_workspace_id &&
              locateRevision?.(revisedClaim, verifyRevision, preview.isFetching)) || (
              <a href={workbenchHref({ claimId: revisedClaim })}>{t("workResults.premise.openRevised")}</a>
            ))}
        </div>
      )}
      {!current.proposal && !["revised", "dismissed"].includes(current.placement.status) && (
        <p>{resultReasonLabel(t, current.placement.reason)}</p>
      )}
      {current.proposal && !decision && !mutation.isError && (
        <>
          <p>{t("workResults.premise.effect")}</p>
          <label className="work-results-picker">
            {t("workResults.premise.reason")}
            <textarea
              maxLength={2000}
              value={reason}
              disabled={!fresh}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>
          <div className="work-results-placement-actions">
            <Button
              unstyled
              type="button"
              className="button primary-button"
              disabled={!fresh || !reason.trim()}
              onClick={() => review("revise")}
            >
              {t("workResults.premise.revise")}
            </Button>
            <Button
              unstyled
              type="button"
              className="button"
              disabled={!fresh || !reason.trim()}
              onClick={() => review("reject")}
            >
              {t("workResults.premise.dismiss")}
            </Button>
          </div>
        </>
      )}
      {mutation.isPending && <p role="status">{t("workResults.placementDecision.recording")}</p>}
      {mutation.isError && <WorkResultFault error={mutation.error} fallback="decisionUnknown" retry={refresh} />}
    </section>
  );
}
