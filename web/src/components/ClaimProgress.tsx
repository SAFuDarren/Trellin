import type { TFunction } from "i18next";
import type { ClaimProgress } from "../workbench/claimProgress";
import { statusText } from "../workbench/text";
import { StatusMark } from "../ui/StatusMark";
import { statusSpec } from "../ui/status";
import "../styles/claim-progress.css";

export function claimProgressText(t: TFunction, progress: ClaimProgress | undefined, status: string | undefined) {
  const recorded = progress?.state;
  const state =
    status === "proved"
      ? undefined
      : status === "needs_recheck" && recorded !== "decision" && recorded !== "review"
        ? "recheck"
        : recorded;
  const spec = state ? statusSpec("progress", state) : statusSpec("claim", status ?? "");
  const count = progress?.obligations;
  const empty = count?.total === 0 && status !== "proved";
  return {
    state,
    status,
    label: state ? t(spec.key) : statusText(t, status),
    tone: spec.tone,
    count: count?.total ? t("claimProgress.obligations", count) : undefined,
    emptyCountLabel: empty ? t("claimProgress.noObligations") : undefined,
    emptyCountHint: empty ? t("claimProgress.noObligationsHint") : undefined,
  };
}

export function ClaimProgressSummary({
  label,
  tone,
  status,
  state,
  nodeValue,
  primaryShown = false,
  count,
  emptyCountLabel,
  emptyCountHint,
  detail,
  showState = true,
}: ReturnType<typeof claimProgressText> & {
  detail?: string | null;
  showState?: boolean;
  nodeValue?: string;
  primaryShown?: boolean;
}) {
  if (!showState && !count && !emptyCountLabel && !detail) return null;
  return (
    <span className="claim-progress">
      {showState && (
        <span className="claim-progress-state" data-tone={tone}>
          {nodeValue !== undefined ? (
            <StatusMark kind="node" value={nodeValue} label={label} />
          ) : state && !(state === "recheck" && status === "needs_recheck") ? (
            <StatusMark kind="progress" value={state} />
          ) : (
            !primaryShown && <StatusMark kind="claim" value={status ?? ""} />
          )}
          <span>{label}</span>
        </span>
      )}
      {count ? (
        <span className="claim-progress-count">{count}</span>
      ) : emptyCountLabel ? (
        <span className="claim-progress-empty" title={emptyCountHint}>
          {emptyCountLabel}
        </span>
      ) : (
        detail && <span>{detail}</span>
      )}
    </span>
  );
}
