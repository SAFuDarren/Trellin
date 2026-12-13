import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { activityText, modelName, timeText } from "../workbench/text";
import type { ActivityRecord } from "../workbench/types";
import { Chevron, Mark, Spin } from "./Icons";

type GuidanceContext = { channels?: string[]; blocker: string };

/** One line of a model conversation: your note, a live run, a model or Lean reply, or a recorded step. */
export function FeedEntry({
  record,
  link,
  guidanceContext,
}: {
  record: ActivityRecord & { kind: string };
  link?: ReactNode;
  guidanceContext?: GuidanceContext;
}) {
  const { t, i18n } = useTranslation();
  const at = record.at || record.created_at;
  if (record.kind === "guidance") {
    const channel = record.audience ?? "local";
    const towardsCodex = channel === "codex";
    const blocked = guidanceContext?.channels && !guidanceContext.channels.includes(channel);
    const [progress, detail] = record.submitted_at
      ? [
          t(towardsCodex ? "chat.submittedCodex" : "chat.submittedLocal"),
          timeText(i18n.language, record.submitted_at, true),
        ]
      : record.current_scope === false
        ? [t("chat.staleGuidance"), guidanceContext && t("chat.staleGuidanceNext")]
        : blocked
          ? [t("chat.blockedGuidance"), guidanceContext.blocker]
          : [
              t(towardsCodex ? "chat.waitingCodex" : "chat.waitingLocal"),
              guidanceContext && t(towardsCodex ? "chat.guidanceNextCodex" : "chat.guidanceNextLocal"),
            ];
    const audience = t(`audience.${channel}`);
    return (
      <li data-from="you">
        <p className="bubble">{record.text ?? ""}</p>
        <div className="guidance-note-status" role="status">
          <strong>{progress}</strong>
          {detail && <span>{detail}</span>}
        </div>
        <span className="speaker">
          {[t("chat.you"), timeText(i18n.language, at, true), t("chat.sentTo", { audience })]
            .filter(Boolean)
            .join(" · ")}
        </span>
        {link}
      </li>
    );
  }
  if (record.kind === "agent_feedback" || record.kind === "verifier_feedback") {
    return (
      <li>
        <span className="speaker">
          <b>{record.kind === "agent_feedback" ? modelName(t, record) : t("chat.lean")}</b>
          {timeText(i18n.language, at, true)}
        </span>
        <p className="message">{record.text ?? ""}</p>
        {link}
      </li>
    );
  }
  const { label, state, detail } = activityText(t, record);
  const live = record.state === "running" && ["model", "worker", "lean", "task"].includes(record.kind);
  const tone = ["failed", "blocked", "lease_expired", "budget_exhausted", "proof_search_blocked"].includes(record.state)
    ? "bad"
    : ["queued", "waiting_retry", "waiting_dependency"].includes(record.state)
      ? "planned"
      : ["succeeded", "completed", "finished", "lemma_verified", "route_checked"].includes(record.state)
        ? "ok"
        : "";
  return (
    <li>
      <details>
        <summary className={live ? "live" : "tool"}>
          <Chevron />
          {live ? (
            <>
              <Spin />
              <b>{record.kind === "model" ? modelName(t, record) : label}</b>
              {record.kind === "worker" ? t("chat.workerRunning") : t("chat.taskRunning")}
            </>
          ) : (
            <>
              {record.kind === "model" ? `${label} · ${modelName(t, record)}` : label}
              <span className="result">
                <Mark tone={tone} />
                {state}
              </span>
              {timeText(i18n.language, at, true)}
            </>
          )}
          <span className="sr-only">{t("activityCopy.original")}</span>
        </summary>
        <p className="message">{[record.kind, record.state].join(" · ")}</p>
        {record.text && record.text !== detail && <p className="message">{record.text}</p>}
      </details>
      {detail && <p className="message">{detail}</p>}
      {link}
    </li>
  );
}
