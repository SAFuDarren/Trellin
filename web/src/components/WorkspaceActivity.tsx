import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import type { TeamAgent } from "../api/teamAgents";
import {
  ACTIVITY_SOURCES,
  SNOOZE_DAY_MS,
  SNOOZE_HOUR_MS,
  archiveCompleted,
  archiveRead,
  archiveRows,
  countTriageViews,
  filterByTriage,
  isEffectiveSnoozed,
  isRowArchived,
  isRowRead,
  markAllRead,
  markRead,
  markUnread,
  readTriageState,
  snoozeRow,
  unarchiveRows,
  unsnoozeRow,
  writeTriageState,
  type ActivitySource,
  type TriageMap,
  type TriageView,
} from "../shell/activityTriage";
import { reviewItemHref, reviewItemKindLabel, reviewResultName } from "../shell/reviewItems";
import { destinationHref } from "../shell/spaces";
import { describeAgentTask, describeJob, providerModelLabel } from "../shell/workDescriptions";
import {
  ACTIVITY_STATES,
  type ActivityRow,
  type ActivityState,
  type WorkspaceActivity,
} from "../shell/workspaceActivity";
import { Button } from "../ui/Button";
import { Menu } from "../ui/Menu";
import { formatRelativeTime } from "../ui/RelativeTime";
import { StatusMark } from "../ui/StatusMark";
import { Tabs } from "../ui/Tabs";
import { timeText } from "../workbench/text";

const FILTERS = ["all", ...ACTIVITY_STATES] as const;
const SOURCE_FILTERS = ["all", ...ACTIVITY_SOURCES] as const;

export const relativeTime = formatRelativeTime;

export function workspaceActivityDisplay(t: TFunction, agents: ReadonlyMap<string, TeamAgent>, row: ActivityRow) {
  // The Completed filter also contains cancelled jobs and returned tasks. Keep their original status.
  const activityMark = { kind: "activity", value: row.state } as const;
  switch (row.source) {
    case "job": {
      const { job } = row;
      const described = describeJob(t, job);
      return {
        title: job.claim_title || described.kindLabel,
        mark: { kind: "job", value: described.state } as const,
        status: described.stateLabel,
        details: [job.claim_title && described.kindLabel, described.targetLabel, described.actor],
        url: destinationHref("team", "jobs"),
      };
    }
    case "work": {
      const described = describeAgentTask(t, row.task, { agents });
      return {
        title: described.what,
        mark: { kind: "task", value: described.displayStatus } as const,
        status: described.stateLabel,
        details: [described.actor, t("agentWork.title")],
        url: destinationHref("agent-work", row.task.id),
      };
    }
    case "chat": {
      const { thread } = row;
      const turn = thread.latest_turn;
      return {
        title: thread.title,
        mark: activityMark,
        status: t(
          row.state === "running"
            ? "conversations.working"
            : row.state === "completed"
              ? "conversations.replied"
              : "conversations.lastSendFailed",
        ),
        details: [
          agents.get(thread.agent_id ?? "")?.name ||
            providerModelLabel(t, turn?.provider, turn?.model || turn?.requested_model),
          thread.claim_id ? t(thread.node_id ? "conversations.nodeScope" : "conversations.claimScope") : "",
        ],
        url: destinationHref("chat", thread.id),
      };
    }
    case "review": {
      const kind = reviewItemKindLabel(t, row.item);
      const evidence = row.item.kind === "review_evidence";
      // #340: an item without a claim, such as an intake, is named by its own recorded title.
      const own = typeof row.item.detail?.title === "string" ? row.item.detail.title.trim() : "";
      const name = row.item.claim_title || own;
      return {
        title: evidence ? reviewResultName(row.item) || kind : name || kind,
        mark: activityMark,
        status: evidence ? t("review.title") : t(`workspaceActivity.filter.${row.state}`),
        details: [evidence ? row.item.claim_title : name && kind],
        url: reviewItemHref(row.item),
      };
    }
  }
}

export function WorkspaceActivityList({
  activity,
  agents,
  selectedFilter,
  onFilter,
  loading,
  unavailable,
  onNavigate,
  onOpenProof,
  onOpenThread,
  triageWorkspace,
}: {
  activity: WorkspaceActivity;
  agents: ReadonlyMap<string, TeamAgent>;
  selectedFilter: ActivityState | "all";
  onFilter: (filter: ActivityState | "all") => void;
  loading: boolean;
  unavailable: boolean;
  onNavigate?: () => void;
  onOpenProof: (claimId: string, nodeId?: string) => void;
  onOpenThread: (thread: Extract<ActivityRow, { source: "chat" }>["thread"]) => void;
  triageWorkspace?: string;
}) {
  const { t, i18n } = useTranslation();
  const triageEnabled = Boolean(triageWorkspace);
  const hasActivity = activity.rows.length > 0;
  const filter = hasActivity ? selectedFilter : "all";
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const tick = window.setInterval(() => setNow(Date.now()), 30_000);
    return () => window.clearInterval(tick);
  }, []);

  const [triageMap, setTriageMap] = useState<TriageMap>(() =>
    triageWorkspace ? readTriageState(triageWorkspace) : {},
  );
  const [triageView, setTriageView] = useState<TriageView>("active");
  const [sourceFilter, setSourceFilter] = useState<ActivitySource | "all">("all");
  const [undoSnapshot, setUndoSnapshot] = useState<TriageMap | null>(null);
  const [undoNotice, setUndoNotice] = useState<string | null>(null);
  const [activeRowId, setActiveRowId] = useState<string | null>(null);

  useEffect(() => {
    if (!triageWorkspace) return;
    setTriageMap(readTriageState(triageWorkspace));
    setUndoSnapshot(null);
    setUndoNotice(null);
  }, [triageWorkspace]);

  const commitTriage = useCallback(
    (next: TriageMap, notice?: string) => {
      if (!triageWorkspace) return;
      setUndoSnapshot(triageMap);
      setTriageMap(next);
      writeTriageState(triageWorkspace, next);
      setUndoNotice(notice ?? null);
    },
    [triageMap, triageWorkspace],
  );

  const persistReadSilently = useCallback(
    (id: string) => {
      if (!triageWorkspace || isRowRead(triageMap, id)) return;
      const next = markRead(triageMap, [id]);
      setTriageMap(next);
      writeTriageState(triageWorkspace, next);
    },
    [triageMap, triageWorkspace],
  );

  const handleUndo = useCallback(() => {
    if (!triageWorkspace || !undoSnapshot) return;
    setTriageMap(undoSnapshot);
    writeTriageState(triageWorkspace, undoSnapshot);
    setUndoSnapshot(null);
    setUndoNotice(null);
  }, [triageWorkspace, undoSnapshot]);

  const stateRows = filter === "all" ? activity.rows : activity.rowsByState[filter];
  const triageCounts = useMemo(
    () => (triageEnabled ? countTriageViews(activity.rows, triageMap, now) : null),
    [activity.rows, now, triageEnabled, triageMap],
  );
  const rows = useMemo(
    () => (triageEnabled ? filterByTriage(stateRows, triageMap, triageView, sourceFilter, now) : stateRows),
    [now, sourceFilter, stateRows, triageEnabled, triageMap, triageView],
  );

  const targetRow = useMemo(() => rows.find((row) => row.id === activeRowId) ?? rows[0] ?? null, [activeRowId, rows]);

  useEffect(() => {
    if (!triageEnabled) return;
    function onKeyDown(event: KeyboardEvent) {
      if (
        event.defaultPrevented ||
        event.repeat ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        event.isComposing
      ) {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable ||
          target.closest('[role="menu"]'))
      ) {
        return;
      }
      const key = event.key.toLowerCase();
      if (key === "z" && undoSnapshot) {
        event.preventDefault();
        handleUndo();
        return;
      }
      if (!targetRow) return;
      if (key === "e") {
        event.preventDefault();
        if (isRowArchived(triageMap, targetRow.id)) {
          commitTriage(unarchiveRows(triageMap, [targetRow.id]), t("workspaceActivity.triage.restored"));
        } else {
          commitTriage(archiveRows(triageMap, [targetRow.id]), t("workspaceActivity.triage.archivedNotice"));
        }
      } else if (key === "h") {
        event.preventDefault();
        if (isEffectiveSnoozed(triageMap, targetRow, now)) {
          commitTriage(unsnoozeRow(triageMap, targetRow.id), t("workspaceActivity.triage.wokeNotice"));
        } else {
          const until = new Date(Date.now() + SNOOZE_HOUR_MS).toISOString();
          commitTriage(snoozeRow(triageMap, targetRow, until), t("workspaceActivity.triage.snoozedNotice"));
        }
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [commitTriage, handleUndo, now, t, targetRow, triageEnabled, triageMap, undoSnapshot]);

  const tabItems = triageCounts
    ? [
        { id: "active", label: `${t("workspaceActivity.triage.view.active")} (${triageCounts.active})` },
        { id: "unread", label: `${t("workspaceActivity.triage.view.unread")} (${triageCounts.unread})` },
        { id: "snoozed", label: `${t("workspaceActivity.triage.view.snoozed")} (${triageCounts.snoozed})` },
        { id: "archived", label: `${t("workspaceActivity.triage.view.archived")} (${triageCounts.archived})` },
      ]
    : [];

  return (
    <div className="agent-dock-activity" data-triage={triageEnabled ? "true" : undefined}>
      {triageEnabled && hasActivity && (
        <div className="activity-triage-toolbar">
          <Tabs
            label={t("workspaceActivity.triage.views")}
            items={tabItems}
            value={triageView}
            onChange={(id) => setTriageView(id as TriageView)}
          />
          <div className="activity-triage-actions">
            {undoSnapshot && (
              <Button variant="ghost" size="compact" aria-keyshortcuts="Z" onClick={handleUndo}>
                {t("workspaceActivity.triage.undo")}
              </Button>
            )}
            <Menu
              label={t("workspaceActivity.triage.bulkActions")}
              placement="bottom-end"
              triggerClassName="button ui-button ui-button-compact"
              trigger={t("workspaceActivity.triage.bulkActions")}
              groups={[
                {
                  options: [
                    {
                      id: "mark-all-read",
                      label: t("workspaceActivity.triage.markAllRead"),
                      onSelect: () => {
                        const targets = activity.rows.filter((row) => !isRowArchived(triageMap, row.id));
                        commitTriage(markAllRead(triageMap, targets), t("workspaceActivity.triage.markedAllRead"));
                      },
                    },
                    {
                      id: "archive-read",
                      label: t("workspaceActivity.triage.archiveRead"),
                      onSelect: () =>
                        commitTriage(
                          archiveRead(triageMap, activity.rows, Date.now()),
                          t("workspaceActivity.triage.archivedRead"),
                        ),
                    },
                    {
                      id: "archive-completed",
                      label: t("workspaceActivity.triage.archiveCompleted"),
                      onSelect: () =>
                        commitTriage(
                          archiveCompleted(triageMap, activity.rows),
                          t("workspaceActivity.triage.archivedCompleted"),
                        ),
                    },
                  ],
                },
              ]}
            />
          </div>
        </div>
      )}
      {triageEnabled && undoNotice && undoSnapshot && (
        <div className="activity-triage-status" role="status">
          <span>{undoNotice}</span>
          <Button variant="ghost" size="compact" aria-keyshortcuts="Z" onClick={handleUndo}>
            {t("workspaceActivity.triage.undo")}
          </Button>
        </div>
      )}
      {hasActivity && (
        <div className="agent-dock-activity-filters" role="group" aria-label={t("workspaceActivity.filters")}>
          {FILTERS.map((state) => (
            <Button unstyled key={state} aria-pressed={filter === state} onClick={() => onFilter(state)}>
              {t(`workspaceActivity.filter.${state}`)}
            </Button>
          ))}
        </div>
      )}
      {triageEnabled && hasActivity && (
        <div
          className="agent-dock-activity-filters activity-triage-sources"
          role="group"
          aria-label={t("workspaceActivity.source.label")}
        >
          {SOURCE_FILTERS.map((source) => (
            <Button
              unstyled
              key={source}
              aria-pressed={sourceFilter === source}
              onClick={() => setSourceFilter(source)}
            >
              {t(`workspaceActivity.source.${source}`)}
            </Button>
          ))}
        </div>
      )}
      <div className="agent-dock-activity-body">
        {unavailable && <p role="status">{t("agentDock.activityUnavailable")}</p>}
        {rows.length ? (
          <ul>
            {rows.map((row, index) => {
              const { title, status, mark, details, url } = workspaceActivityDisplay(t, agents, row);
              const previous = index > 0 ? rows[index - 1] : undefined;
              const claimId = row.claimId;
              const sameClaimAsPrevious = Boolean(
                claimId && previous?.claimId === claimId && row.source === "job" && previous.source === "job",
              );
              const heading = sameClaimAsPrevious ? details[0] || title : title;
              const summary = (sameClaimAsPrevious ? details.slice(1) : details).filter(Boolean).join(" · ");
              const caption =
                row.time &&
                t(`workspaceActivity.time.${row.time.kind}`, {
                  time: relativeTime(i18n.language, row.time.at, now),
                });
              const read = triageEnabled ? isRowRead(triageMap, row.id) : true;
              const archived = triageEnabled ? isRowArchived(triageMap, row.id) : false;
              const snoozed = triageEnabled ? isEffectiveSnoozed(triageMap, row, now) : false;
              const snoozedUntil = snoozed ? triageMap[row.id]?.snoozedUntil : undefined;
              const content = (
                <>
                  <strong>
                    {triageEnabled && !read && !archived && <span className="activity-unread-dot" aria-hidden="true" />}
                    {heading}
                  </strong>
                  <span className="activity-row-state">
                    <StatusMark {...mark} />
                    {status}
                  </span>
                  {(summary || row.time || snoozedUntil) && (
                    <small>
                      {summary}
                      {summary && row.time && " · "}
                      {row.time && (
                        <time dateTime={row.time.at} title={timeText(i18n.language, row.time.at, true)}>
                          {caption}
                        </time>
                      )}
                      {snoozedUntil && (
                        <>
                          {(summary || row.time) && " · "}
                          <time dateTime={snoozedUntil} title={timeText(i18n.language, snoozedUntil, true)}>
                            {t("workspaceActivity.triage.snoozedUntil", {
                              time: timeText(i18n.language, snoozedUntil, false),
                            })}
                          </time>
                        </>
                      )}
                    </small>
                  )}
                </>
              );
              const primary =
                row.source === "job" && claimId ? (
                  <Button
                    unstyled
                    onClick={() => {
                      persistReadSilently(row.id);
                      onNavigate?.();
                      onOpenProof(claimId, row.nodeId ?? undefined);
                    }}
                  >
                    {content}
                  </Button>
                ) : (
                  <a
                    href={url}
                    onClick={(event) => {
                      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                      persistReadSilently(row.id);
                      if (row.source === "chat") {
                        event.preventDefault();
                        onOpenThread(row.thread);
                      } else {
                        onNavigate?.();
                      }
                    }}
                  >
                    {content}
                  </a>
                );
              return (
                <li
                  key={row.id}
                  data-activity-source={row.source}
                  data-activity-state={row.state}
                  data-activity-id={row.id}
                  data-grouped-claim={sameClaimAsPrevious ? "true" : undefined}
                  data-read={triageEnabled ? String(read) : undefined}
                  data-archived={archived ? "true" : undefined}
                  data-snoozed={snoozed ? "true" : undefined}
                  onMouseEnter={triageEnabled ? () => setActiveRowId(row.id) : undefined}
                  onFocus={triageEnabled ? () => setActiveRowId(row.id) : undefined}
                >
                  {triageEnabled ? (
                    <div className="activity-row-triage">
                      {primary}
                      <div className="activity-row-actions">
                        <Button
                          variant="ghost"
                          size="compact"
                          onClick={() =>
                            commitTriage(read ? markUnread(triageMap, [row.id]) : markRead(triageMap, [row.id]))
                          }
                        >
                          {t(read ? "workspaceActivity.triage.markUnread" : "workspaceActivity.triage.markRead")}
                        </Button>
                        {!archived && (
                          <Menu
                            label={t("workspaceActivity.triage.snooze")}
                            placement="bottom-end"
                            triggerClassName="button ui-button ui-button-ghost ui-button-compact"
                            trigger={t(snoozed ? "workspaceActivity.triage.wakeUp" : "workspaceActivity.triage.snooze")}
                            groups={[
                              {
                                options: snoozed
                                  ? [
                                      {
                                        id: "wake",
                                        label: t("workspaceActivity.triage.wakeUp"),
                                        onSelect: () =>
                                          commitTriage(
                                            unsnoozeRow(triageMap, row.id),
                                            t("workspaceActivity.triage.wokeNotice"),
                                          ),
                                      },
                                    ]
                                  : [
                                      {
                                        id: "snooze-1h",
                                        label: t("workspaceActivity.triage.snoozeHour"),
                                        shortcut: "H",
                                        onSelect: () =>
                                          commitTriage(
                                            snoozeRow(
                                              triageMap,
                                              row,
                                              new Date(Date.now() + SNOOZE_HOUR_MS).toISOString(),
                                            ),
                                            t("workspaceActivity.triage.snoozedNotice"),
                                          ),
                                      },
                                      {
                                        id: "snooze-1d",
                                        label: t("workspaceActivity.triage.snoozeDay"),
                                        onSelect: () =>
                                          commitTriage(
                                            snoozeRow(
                                              triageMap,
                                              row,
                                              new Date(Date.now() + SNOOZE_DAY_MS).toISOString(),
                                            ),
                                            t("workspaceActivity.triage.snoozedNotice"),
                                          ),
                                      },
                                    ],
                              },
                            ]}
                          />
                        )}
                        <Button
                          variant="ghost"
                          size="compact"
                          aria-keyshortcuts="E"
                          onClick={() =>
                            commitTriage(
                              archived ? unarchiveRows(triageMap, [row.id]) : archiveRows(triageMap, [row.id]),
                              t(
                                archived
                                  ? "workspaceActivity.triage.restored"
                                  : "workspaceActivity.triage.archivedNotice",
                              ),
                            )
                          }
                        >
                          {t(archived ? "workspaceActivity.triage.restore" : "workspaceActivity.triage.archive")}
                        </Button>
                      </div>
                    </div>
                  ) : (
                    primary
                  )}
                </li>
              );
            })}
          </ul>
        ) : loading ? (
          <p role="status">{t("common.loading")}</p>
        ) : (
          !unavailable && (
            <p className="agent-dock-activity-empty">
              <span>
                {t(
                  triageEnabled && hasActivity
                    ? `workspaceActivity.triage.empty.${triageView}`
                    : filter === "all"
                      ? "agentDock.noActivity"
                      : "workspaceActivity.noMatches",
                )}
              </span>{" "}
              {!hasActivity ? (
                <a href={destinationHref("agent-work")} onClick={onNavigate}>
                  {t("workspaceActivity.openWork")}
                </a>
              ) : (
                <Button
                  unstyled
                  onClick={() => {
                    onFilter("all");
                    if (triageEnabled) {
                      setSourceFilter("all");
                      setTriageView("active");
                    }
                  }}
                >
                  {t("workspaceActivity.showAll")}
                </Button>
              )}
            </p>
          )
        )}
      </div>
    </div>
  );
}
