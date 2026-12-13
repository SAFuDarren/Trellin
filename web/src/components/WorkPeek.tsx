import { useEffect, useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { AgentWorkSummary } from "../api/agentWork";
import type { Claim } from "../api/client";
import type { ProofTask } from "../api/proofTask";
import type { ActivityRow } from "../shell/workspaceActivity";
import type { AgentChatAnchor } from "./AgentChatDock";
import { AgentWorkDetail } from "../pages/AgentWorkPage";
import { ClaimReader } from "./ClaimReader";
import { EvidenceReview, OtherItem } from "../pages/ReviewPage";
import { canNavigateWork, resolveWaiting, stepTarget, useWork, type PeekTarget } from "../shell/workContext";
import { laneGroups } from "../workbench/claimBoard";
import type { ClaimProgress } from "../workbench/claimProgress";
import type { AtlasClaim } from "../workbench/types";
import { ClarificationReview } from "./ClarificationReview";
import { IntakeReview } from "./IntakeReview";
import { WorkbenchIcon } from "./Icons";
import { WaitingStatus } from "./WorkPanel";
import { workspaceActivityDisplay } from "./WorkspaceActivity";
import "../styles/work-panel.css";

export type WorkPeekData = {
  session: string;
  claims: ReadonlyMap<string, Claim>;
  atlas: ReadonlyMap<string, AtlasClaim>;
  progress: ReadonlyMap<string, ClaimProgress>;
  activity: readonly ActivityRow[];
  proofTask?: ProofTask;
  onAsk: (anchor: AgentChatAnchor) => void;
  onNewProof: (claimId: string) => void;
  tasks: AgentWorkSummary[];
  reviewWorkspace?: string;
  signer?: string;
  clarificationWorkspace?: string;
  onOpen: (claimId: string, nodeId?: string) => void;
};

export function WorkPeek(data: WorkPeekData) {
  const { t, i18n } = useTranslation();
  const work = useWork()!;
  const panel = useRef<HTMLElement>(null);
  const [notice, setNotice] = useState("");
  const selected = work.peek!;
  // Pins and related claims can start outside the board order. Keep J/K in the same order as the list.
  const lanes = laneGroups(
    selected.kind === "claim"
      ? [...new Set([...selected.order, selected.id])].flatMap((id) => data.claims.get(id) ?? [])
      : [],
    i18n.language,
  );
  const target =
    selected.kind === "claim"
      ? { ...selected, order: lanes.flatMap((lane) => lane.claims.map(({ id }) => id)) }
      : selected;
  const waiting = target.kind === "waiting" ? resolveWaiting(work.shown, target) : null;
  const previous = stepTarget(target, work.shown, -1);
  const next = stepTarget(target, work.shown, 1);
  const move = (to: PeekTarget | null) => {
    if (!to) return;
    setNotice("");
    work.setPeek(to);
  };
  const close = () => work.setPeek(null);

  useEffect(() => {
    panel.current?.focus();
  }, []);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const key = event.key.toLowerCase();
      if ((key !== "j" && key !== "k") || !canNavigateWork(event)) return;
      event.preventDefault();
      move(key === "j" ? next : previous);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const navigation = (
    <>
      <button
        type="button"
        className="icon-button"
        aria-label={t("workPeek.previous")}
        title={t("workPeek.previous")}
        aria-keyshortcuts="K"
        disabled={!previous}
        onClick={() => move(previous)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="m18 15-6-6-6 6" />
        </svg>
      </button>
      <button
        type="button"
        className="icon-button"
        aria-label={t("workPeek.next")}
        title={t("workPeek.next")}
        aria-keyshortcuts="J"
        disabled={!next}
        onClick={() => move(next)}
      >
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="m6 9 6 6 6-6" />
        </svg>
      </button>
    </>
  );
  if (target.kind === "claim") return <ClaimReader data={data} target={target} lanes={lanes} navigation={navigation} />;

  let title = t("workPeek.title");
  let body: ReactNode;
  if (!waiting && work.waitingStatus) {
    body = <WaitingStatus />;
  } else if (!waiting) {
    body = (
      <div className="work-peek-done" role="status">
        <strong>{t("workPeek.allDone")}</strong>
        <span>{t("workPeek.allDoneReason")}</span>
      </div>
    );
  } else {
    const { item } = waiting;
    const display = workspaceActivityDisplay(t, work.agents, item.row);
    title = display.title;
    const row = item.row;
    if (row.source === "review" && row.item.kind === "review_evidence" && row.item.claim_id) {
      body = (
        <EvidenceReview
          key={row.item.item_id}
          session={data.session}
          item={row.item}
          reviewWorkspace={data.reviewWorkspace}
          signer={data.signer}
          onOpen={data.onOpen}
          onDecided={setNotice}
        />
      );
    } else if (row.source === "review" && row.item.kind === "clarify_formalization" && data.clarificationWorkspace) {
      body = (
        <ClarificationReview
          key={row.item.item_id}
          session={data.session}
          workspace={data.clarificationWorkspace}
          id={row.item.item_id}
          onConfirmed={(kind) => setNotice(t(`clarifications.confirmed.${kind}`))}
        />
      );
    } else if (row.source === "review" && row.item.kind === "confirm_intake") {
      body = (
        <IntakeReview
          key={row.item.item_id}
          session={data.session}
          item={row.item}
          signer={data.signer}
          onOpen={data.onOpen}
          onDecided={setNotice}
        />
      );
    } else if (row.source === "review") {
      body = <OtherItem key={row.item.item_id} item={row.item} onOpen={data.onOpen} />;
    } else if (row.source === "work") {
      body = <AgentWorkDetail key={row.task.id} session={data.session} id={row.task.id} tasks={data.tasks} />;
    } else {
      body = (
        <div className="work-peek-run">
          <p className="work-peek-status">{[display.status, ...display.details].filter(Boolean).join(" · ")}</p>
          <div className="work-peek-actions">
            {row.claimId && (
              <button
                type="button"
                className="button primary"
                onClick={() => data.onOpen(row.claimId!, row.nodeId ?? undefined)}
              >
                {t("projectCanvas.openProof")}
              </button>
            )}
            <a className="button" href={display.url}>
              {t("workPanel.openPage")}
            </a>
          </div>
        </div>
      );
    }
  }

  return (
    <aside ref={panel} className="work-peek" role="dialog" aria-modal="false" aria-label={title} tabIndex={-1}>
      <header className="work-peek-head">
        <span className="work-peek-place">
          {t("workPanel.waitingLabel")}
          {waiting && <small>{t("workPeek.position", { index: waiting.index + 1, count: work.shown.length })}</small>}
        </span>
        {navigation}
        <button
          type="button"
          className="icon-button"
          aria-label={t("workPeek.close")}
          title={t("workPeek.close")}
          aria-keyshortcuts="Escape"
          onClick={close}
        >
          <WorkbenchIcon name="cancel" />
        </button>
      </header>
      {notice && (
        <p className="work-peek-notice" role="status">
          {notice}
        </p>
      )}
      <div className="work-peek-body">{body}</div>
    </aside>
  );
}
