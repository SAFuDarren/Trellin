// SPDX-License-Identifier: Apache-2.0
import { useTranslation } from "react-i18next";
import type { DispatchEvent, DispatchRunSnapshot } from "../api/projectCanvas";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import "./project-canvas-dispatch.css";

const PRIORITY_EVENTS = new Set([
  "route.refuted",
  "task.verified",
  "task.unlocked",
  "task.needs_recheck",
  "attempt.unknown_outcome",
  "blocker.opened",
]);

export type DispatchChangeItem = {
  runId: string;
  claimId?: string | null;
  event: DispatchEvent;
};

export type DispatchClaimSummary = {
  refutedRoutes: number;
  unlockedTasks: number;
  verifiedTasks: number;
  needsRecheck: number;
  openBlockers: number;
  runCount: number;
};

export function summarizeDispatchByClaim(runs: readonly DispatchRunSnapshot[]): Map<string, DispatchClaimSummary> {
  const byClaim = new Map<string, DispatchClaimSummary>();
  for (const snapshot of runs) {
    const claimId = snapshot.run.claim_id;
    if (!claimId) continue;
    const entry = byClaim.get(claimId) ?? {
      refutedRoutes: 0,
      unlockedTasks: 0,
      verifiedTasks: 0,
      needsRecheck: 0,
      openBlockers: 0,
      runCount: 0,
    };
    const replayed = snapshot.replayed;
    entry.runCount++;
    entry.refutedRoutes += replayed
      ? Object.keys(replayed.refuted_routes).length
      : snapshot.routes.filter((rt) => rt.status === "refuted").length;
    entry.unlockedTasks += replayed ? Object.keys(replayed.unlocked_counts).length : 0;
    entry.verifiedTasks += replayed ? replayed.verified_task_ids.length : 0;
    entry.needsRecheck += replayed ? replayed.needs_recheck_task_ids.length : 0;
    entry.openBlockers += replayed ? replayed.open_blocker_count : 0;
    byClaim.set(claimId, entry);
  }
  return byClaim;
}

export function summarizeDispatchTotals(runs: readonly DispatchRunSnapshot[]): DispatchClaimSummary {
  const total: DispatchClaimSummary = {
    refutedRoutes: 0,
    unlockedTasks: 0,
    verifiedTasks: 0,
    needsRecheck: 0,
    openBlockers: 0,
    runCount: runs.length,
  };
  for (const snapshot of runs) {
    const replayed = snapshot.replayed;
    total.refutedRoutes += replayed
      ? Object.keys(replayed.refuted_routes).length
      : snapshot.routes.filter((rt) => rt.status === "refuted").length;
    total.unlockedTasks += replayed ? Object.keys(replayed.unlocked_counts).length : 0;
    total.verifiedTasks += replayed ? replayed.verified_task_ids.length : 0;
    total.needsRecheck += replayed ? replayed.needs_recheck_task_ids.length : 0;
    total.openBlockers += replayed ? replayed.open_blocker_count : 0;
  }
  return total;
}

export function recentDispatchChanges(runs: readonly DispatchRunSnapshot[], limit = 12): DispatchChangeItem[] {
  const items: DispatchChangeItem[] = [];
  for (const snapshot of runs) {
    for (const event of snapshot.events ?? []) {
      if (!PRIORITY_EVENTS.has(event.event_type)) continue;
      items.push({ runId: snapshot.run.id, claimId: snapshot.run.claim_id, event });
    }
  }
  return items.sort((a, b) => b.event.seq - a.event.seq).slice(0, limit);
}

function routeTone(status: string): "neutral" | "accent" | "ok" | "review" | "bad" {
  if (status === "refuted") return "bad";
  if (status === "verified" || status === "completed") return "ok";
  if (status === "needs_recheck" || status === "paused") return "review";
  if (status === "active" || status === "running") return "accent";
  return "neutral";
}

function eventTone(eventType: string): "neutral" | "accent" | "ok" | "review" | "bad" {
  if (eventType === "route.refuted" || eventType === "attempt.unknown_outcome") return "bad";
  if (eventType === "task.verified") return "ok";
  if (eventType === "task.unlocked") return "accent";
  if (eventType === "task.needs_recheck" || eventType === "blocker.opened") return "review";
  return "neutral";
}

export function ProjectCanvasDispatch({
  runs,
  claimTitle,
  onLocate,
  onClose,
}: {
  runs: readonly DispatchRunSnapshot[];
  claimTitle: (id: string) => string | undefined;
  onLocate: (claimId: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const totals = summarizeDispatchTotals(runs);
  const changes = recentDispatchChanges(runs);

  return (
    <div className="dispatch-panel">
      <header className="dispatch-panel-head">
        <div>
          <h2>{t("projectCanvas.dispatch.title")}</h2>
          <p>{t("projectCanvas.dispatch.subtitle")}</p>
        </div>
        <Button variant="ghost" size="compact" onClick={onClose}>
          {t("projectCanvas.dispatch.close")}
        </Button>
      </header>

      <div className="dispatch-summary-row" role="group" aria-label={t("projectCanvas.dispatch.summary")}>
        {totals.refutedRoutes > 0 && (
          <Badge tone="bad">{t("projectCanvas.dispatch.refutedCount", { count: totals.refutedRoutes })}</Badge>
        )}
        {totals.unlockedTasks > 0 && (
          <Badge tone="accent">{t("projectCanvas.dispatch.unlockedCount", { count: totals.unlockedTasks })}</Badge>
        )}
        {totals.verifiedTasks > 0 && (
          <Badge tone="ok">{t("projectCanvas.dispatch.verifiedCount", { count: totals.verifiedTasks })}</Badge>
        )}
        {totals.needsRecheck > 0 && (
          <Badge tone="review">{t("projectCanvas.dispatch.recheckCount", { count: totals.needsRecheck })}</Badge>
        )}
        {totals.openBlockers > 0 && (
          <Badge tone="review">{t("projectCanvas.dispatch.blockerCount", { count: totals.openBlockers })}</Badge>
        )}
      </div>

      {changes.length > 0 && (
        <section className="dispatch-section" aria-label={t("projectCanvas.dispatch.recentChanges")}>
          <h3>{t("projectCanvas.dispatch.recentChanges")}</h3>
          <ul className="dispatch-change-list">
            {changes.map(({ runId, claimId, event }) => (
              <li key={`${runId}:${event.seq}`} className="dispatch-change-row" data-event-type={event.event_type}>
                <Badge tone={eventTone(event.event_type)}>
                  {t(`projectCanvas.dispatch.events.${event.event_type}`, { defaultValue: event.event_type })}
                </Badge>
                <span className="dispatch-change-detail">
                  {event.route_key && <span className="dispatch-code">{event.route_key}</span>}
                  {event.task_id && <span className="dispatch-code">{event.task_id}</span>}
                  {event.reason && <span>{event.reason}</span>}
                  {event.receipt_id && (
                    <span className="dispatch-receipt">
                      {t("projectCanvas.dispatch.receipt", { id: event.receipt_id })}
                    </span>
                  )}
                </span>
                {claimId && (
                  <Button variant="ghost" size="compact" onClick={() => onLocate(claimId)}>
                    {t("projectCanvas.dispatch.locate")}
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="dispatch-section" aria-label={t("projectCanvas.dispatch.routes")}>
        <h3>{t("projectCanvas.dispatch.routes")}</h3>
        <div className="dispatch-runs">
          {runs.map((snapshot) => {
            const claimId = snapshot.run.claim_id;
            const title = (claimId && claimTitle(claimId)) || snapshot.run.id;
            const unlocked = snapshot.replayed?.unlocked_counts ?? {};
            const reusable = snapshot.tried_routes_ledger?.reusable_results ?? [];
            return (
              <div key={snapshot.run.id} className="dispatch-run-card" data-run-id={snapshot.run.id}>
                <div className="dispatch-run-head">
                  <strong>{title}</strong>
                  <Badge tone={routeTone(snapshot.run.status)}>{snapshot.run.status}</Badge>
                  {claimId && (
                    <Button variant="ghost" size="compact" onClick={() => onLocate(claimId)}>
                      {t("projectCanvas.dispatch.locate")}
                    </Button>
                  )}
                </div>
                <div className="dispatch-route-list">
                  {snapshot.routes.map((route) => {
                    const tasks = snapshot.tasks.filter((task) => task.route_key === route.route_key);
                    return (
                      <details
                        key={route.route_key}
                        className="dispatch-route"
                        data-route-key={route.route_key}
                        data-route-status={route.status}
                      >
                        <summary>
                          <span className="dispatch-route-title">{route.title || route.route_key}</span>
                          <Badge tone={routeTone(route.status)}>
                            {t(`projectCanvas.dispatch.routeStatus.${route.status}`, { defaultValue: route.status })}
                          </Badge>
                          <span className="dispatch-meta">
                            {t("projectCanvas.dispatch.taskCount", { count: tasks.length })}
                          </span>
                        </summary>
                        <div className="dispatch-route-body">
                          {route.status_reason && <p className="dispatch-note">{route.status_reason}</p>}
                          {route.refutation_receipt_id && (
                            <p className="dispatch-receipt">
                              {t("projectCanvas.dispatch.receipt", { id: route.refutation_receipt_id })}
                            </p>
                          )}
                          {tasks.length > 0 && (
                            <ul className="dispatch-task-list">
                              {tasks.map((task) => {
                                const attempts = task.attempts ?? [];
                                const unlockCount = unlocked[task.id] ?? 0;
                                return (
                                  <li key={task.id} className="dispatch-task-row" data-task-id={task.id}>
                                    <div className="dispatch-task-head">
                                      <span>{task.goal_summary || task.id}</span>
                                      <Badge tone={routeTone(task.status)}>{task.status}</Badge>
                                      {unlockCount > 0 && (
                                        <Badge tone="accent">
                                          {t("projectCanvas.dispatch.unlockedTag", { count: unlockCount })}
                                        </Badge>
                                      )}
                                    </div>
                                    {attempts.length > 0 && (
                                      <ul className="dispatch-attempt-list">
                                        {attempts.map((attempt, index) => (
                                          <li
                                            key={attempt.id ?? `${task.id}:${attempt.generation ?? index + 1}`}
                                            className="dispatch-attempt-row"
                                          >
                                            <span>
                                              {t("projectCanvas.dispatch.attempt", {
                                                number: attempt.generation ?? index + 1,
                                              })}
                                            </span>
                                            {attempt.agent_name && <span>{attempt.agent_name}</span>}
                                            {attempt.outcome && (
                                              <span className="dispatch-meta">{attempt.outcome}</span>
                                            )}
                                            {attempt.receipt_id && (
                                              <span className="dispatch-receipt">{attempt.receipt_id}</span>
                                            )}
                                          </li>
                                        ))}
                                      </ul>
                                    )}
                                  </li>
                                );
                              })}
                            </ul>
                          )}
                        </div>
                      </details>
                    );
                  })}
                </div>
                {reusable.length > 0 && (
                  <p className="dispatch-meta">
                    {t("projectCanvas.dispatch.reusableCount", { count: reusable.length })}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
