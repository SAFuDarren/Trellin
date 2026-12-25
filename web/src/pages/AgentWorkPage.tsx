import { useCallback, useLayoutEffect, useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { canManageAgentWork, useAgentWork, type AgentWorkSummary } from "../api/agentWork";
import { Button } from "../ui/Button";
import { Menu, type FloatingGroup } from "../ui";
import { EmptyState } from "../components/EmptyState";
import { WorkbenchIcon } from "../components/Icons";
import { SavedViewsMenu, useSavedViews } from "../components/SavedViewsMenu";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import {
  WorkDisplayMenu,
  WorkStatusColumn,
  WorkTable,
  useWorkDisplayOptions,
  useWorkLayout,
  type WorkDisplayOptions,
  type WorkLayout,
} from "../components/WorkDisplay";
import { WorkSelectionArea, WorkSelectionCheckbox, useWorkItemSelection } from "../components/WorkItemSelection";
import type { BatchAction } from "../shell/batchActions";
import { useWork } from "../shell/workContext";
import { AgentWorkDetail } from "../components/agent-work/AgentWorkDetail";
import { NewAgentWork } from "../components/agent-work/NewAgentWork";
import { AgentTaskStatus, agentTaskHref, agentWorkHref, eligibleInput } from "../components/agent-work/shared";
import { destinationHref } from "../shell/spaces";
import { describeAgentTask, type AgentTaskDescription } from "../shell/workDescriptions";
import { desktopProjectUpgrade } from "../workbench/desktop";
import { timeText } from "../workbench/text";
import { ResearchIssuesPage } from "./ResearchIssuesPage";
import "../styles/project-entry.css";
import "../styles/agent-work.css";

export { AgentWorkDetail };

const TASK_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const BOARD_STATES: AgentTaskDescription["displayStatus"][] = [
  "queued",
  "running",
  "blocked",
  "delivered",
  "deliveryRecorded",
  "accepted",
  "returned",
  "failed",
  "interrupted",
];
const LIST_HORIZONTAL_SCROLL = ".work-display-board, .table-wrap";

type WorkListPosition = {
  scope: string;
  taskId: string;
  top: number;
  left: number;
  innerLeft: number;
};

export function AgentWorkPage(props: {
  session: string;
  sub: string;
  activity: ReactNode;
  proofRunCounts?: { running: number; queued: number };
  onOpenClaim: (id: string) => void;
}) {
  if (props.sub.split("/")[0] === "research-issues") {
    return <ResearchIssuesPage session={props.session} sub={props.sub} onOpenClaim={props.onOpenClaim} />;
  }
  return <AgentTasksPage {...props} />;
}

const DATE_WINDOWS = ["all", "today", "7d", "30d"] as const;
type DateWindow = (typeof DATE_WINDOWS)[number];

type SavedAgentWorkViewState = {
  layout: WorkLayout;
  displayOptions: WorkDisplayOptions;
  statusFilters: string[];
  agentFilters: string[];
  modeFilters: string[];
  dateWindow: DateWindow;
  search: string;
};

function matchesDateWindow(iso: string, window: DateWindow, nowMs: number): boolean {
  if (window === "all") return true;
  const at = Date.parse(iso);
  if (!Number.isFinite(at)) return false;
  const diff = nowMs - at;
  if (window === "today") return diff <= 24 * 60 * 60 * 1000;
  if (window === "7d") return diff <= 7 * 24 * 60 * 60 * 1000;
  return diff <= 30 * 24 * 60 * 60 * 1000;
}

function AgentTasksPage({
  session,
  sub,
  activity,
  proofRunCounts,
}: {
  session: string;
  sub: string;
  activity: ReactNode;
  proofRunCounts?: { running: number; queued: number };
}) {
  const { t } = useTranslation();
  const [layout, setLayout] = useWorkLayout("agent-work", "list");
  const [displayOptions, setDisplayOptions] = useWorkDisplayOptions("agent-work");
  const [statusFilters, setStatusFilters] = useState<ReadonlySet<string>>(new Set());
  const [agentFilters, setAgentFilters] = useState<ReadonlySet<string>>(new Set());
  const [modeFilters, setModeFilters] = useState<ReadonlySet<string>>(new Set());
  const [dateWindow, setDateWindow] = useState<DateWindow>("all");
  const [search, setSearch] = useState("");
  const [searching, setSearching] = useState(false);
  const work = useAgentWork(session);
  const tasks = work.data?.tasks ?? [];
  const [path, target, id] = sub.split("/");
  const waiting = tasks.filter((task) => task.status === "delivered" && canManageAgentWork(task));
  const filtered = path === "waiting";
  const showingActivity = path === "activity";
  const creating = path === "new";
  const taskId = TASK_ID.test(path ?? "") ? path : null;
  const originId = creating && TASK_ID.test(id ?? "") ? id : undefined;
  const candidates = tasks.filter(eligibleInput);
  const predecessor = target === "delivery" ? candidates.find((task) => task.id === originId) : undefined;
  const returnToWaiting = taskId !== null && target === "waiting";
  const listFilter = filtered || returnToWaiting ? "waiting" : "";
  const showingList = path === "" || filtered;
  const baseTasks = listFilter ? waiting : tasks;
  const describedBase = useMemo(
    () => baseTasks.map((task) => ({ task, info: describeAgentTask(t, task) })),
    [baseTasks, t],
  );
  const allStatuses = useMemo(() => [...new Set(describedBase.map(({ info }) => info.displayStatus))], [describedBase]);
  const statusLabels = useMemo(
    () => new Map<string, string>(describedBase.map(({ info }) => [info.displayStatus, info.stateLabel])),
    [describedBase],
  );
  const allAgents = useMemo(() => [...new Set(describedBase.map(({ info }) => info.actor))].sort(), [describedBase]);
  const allModes = useMemo(() => [...new Set(describedBase.map(({ task }) => task.mode))].sort(), [describedBase]);
  const modeLabels = useMemo(
    () => new Map<string, string>(describedBase.map(({ task, info }) => [task.mode, info.kindLabel])),
    [describedBase],
  );
  const visible = useMemo(() => {
    const needle = search.trim().toLocaleLowerCase();
    const nowMs = Date.now();
    const matching = describedBase.filter(({ task, info }) => {
      if (statusFilters.size && !statusFilters.has(info.displayStatus)) return false;
      if (agentFilters.size && !agentFilters.has(info.actor)) return false;
      if (modeFilters.size && !modeFilters.has(task.mode)) return false;
      if (!matchesDateWindow(task.updated_at, dateWindow, nowMs)) return false;
      if (
        needle &&
        ![info.what, task.title, info.actor, info.kindLabel].some((text) => text.toLocaleLowerCase().includes(needle))
      ) {
        return false;
      }
      return true;
    });
    const sorted = [...matching].sort((a, b) => {
      if (displayOptions.sort === "title") return a.info.what.localeCompare(b.info.what, "en");
      if (displayOptions.sort === "created") return b.task.created_at.localeCompare(a.task.created_at);
      return b.task.updated_at.localeCompare(a.task.updated_at);
    });
    return sorted.map(({ task }) => task);
  }, [describedBase, statusFilters, agentFilters, modeFilters, dateWindow, search, displayOptions.sort]);
  const activeFilterCount =
    statusFilters.size +
    agentFilters.size +
    modeFilters.size +
    Number(dateWindow !== "all") +
    Number(Boolean(search.trim()));
  const toggleStatusFilter = (status: string) => {
    setStatusFilters((current) => {
      const next = new Set(current);
      if (next.has(status)) next.delete(status);
      else next.add(status);
      return next;
    });
  };
  const toggleAgentFilter = (agent: string) => {
    setAgentFilters((current) => {
      const next = new Set(current);
      if (next.has(agent)) next.delete(agent);
      else next.add(agent);
      return next;
    });
  };
  const toggleModeFilter = (mode: string) => {
    setModeFilters((current) => {
      const next = new Set(current);
      if (next.has(mode)) next.delete(mode);
      else next.add(mode);
      return next;
    });
  };
  const clearFilters = () => {
    setStatusFilters(new Set());
    setAgentFilters(new Set());
    setModeFilters(new Set());
    setDateWindow("all");
    setSearch("");
  };
  const applySavedView = useCallback(
    (state: SavedAgentWorkViewState) => {
      setLayout(state.layout);
      setDisplayOptions(state.displayOptions);
      setStatusFilters(new Set(state.statusFilters));
      setAgentFilters(new Set(state.agentFilters));
      setModeFilters(new Set(state.modeFilters));
      setDateWindow(state.dateWindow);
      setSearch(state.search);
      setSearching(Boolean(state.search));
    },
    [setDisplayOptions, setLayout],
  );
  const savedViews = useSavedViews<SavedAgentWorkViewState>("agent-work", applySavedView);
  const currentViewState: SavedAgentWorkViewState = {
    layout,
    displayOptions,
    statusFilters: [...statusFilters],
    agentFilters: [...agentFilters],
    modeFilters: [...modeFilters],
    dateWindow,
    search,
  };
  const taskTableColumns = [
    { id: "status", label: t("workDisplay.status") },
    { id: "agent", label: t("agentWork.agent") },
    { id: "mode", label: t("agentWork.taskType") },
    { id: "updated", label: t("agentWork.updated") },
  ];
  const filterGroups: FloatingGroup[] = [
    ...(allStatuses.length
      ? [
          {
            label: t("workDisplay.status"),
            multiple: true,
            options: allStatuses.map((status) => ({
              id: `status:${status}`,
              label: statusLabels.get(status) ?? status,
              current: statusFilters.has(status),
              onSelect: () => toggleStatusFilter(status),
            })),
          },
        ]
      : []),
    ...(allAgents.length
      ? [
          {
            label: t("workDisplay.agentFilter"),
            multiple: true,
            options: allAgents.map((agent) => ({
              id: `agent:${agent}`,
              label: agent,
              current: agentFilters.has(agent),
              onSelect: () => toggleAgentFilter(agent),
            })),
          },
        ]
      : []),
    ...(allModes.length
      ? [
          {
            label: t("agentWork.taskType"),
            multiple: true,
            options: allModes.map((mode) => ({
              id: `mode:${mode}`,
              label: modeLabels.get(mode) ?? mode,
              current: modeFilters.has(mode),
              onSelect: () => toggleModeFilter(mode),
            })),
          },
        ]
      : []),
    {
      label: t("workDisplay.updatedFilter"),
      options: DATE_WINDOWS.map((win) => ({
        id: `date:${win}`,
        label: t(`workDisplay.dateWindows.${win}`),
        current: dateWindow === win,
        onSelect: () => setDateWindow(win),
      })),
    },
  ];
  const scope = `${session}/${layout}/${showingList || taskId ? listFilter : sub}`;
  const selection = useWorkItemSelection(scope, layout === "board" ? [] : visible.map(({ id }) => id));
  const scroll = useRef<HTMLDivElement>(null);
  const position = useRef<WorkListPosition | null>(null);
  const upgrade = desktopProjectUpgrade();

  function taskLink(id: string) {
    return {
      href: agentTaskHref(id, filtered),
      "data-agent-work-task": id,
      onClick(event: MouseEvent<HTMLAnchorElement>) {
        if (
          !scroll.current ||
          event.defaultPrevented ||
          event.button !== 0 ||
          event.metaKey ||
          event.ctrlKey ||
          event.shiftKey ||
          event.altKey
        )
          return;
        position.current = {
          scope,
          taskId: id,
          top: scroll.current.scrollTop,
          left: scroll.current.scrollLeft,
          innerLeft: event.currentTarget.closest(LIST_HORIZONTAL_SCROLL)?.scrollLeft ?? 0,
        };
      },
    };
  }

  useLayoutEffect(() => {
    const saved = position.current;
    if (!saved || !scroll.current) return;
    if (saved.scope !== scope || (!taskId && !showingList)) {
      position.current = null;
      return;
    }
    if (taskId) return;
    const container = scroll.current;
    container.scrollTop = saved.top;
    container.scrollLeft = saved.left;
    const inner = container.querySelector(LIST_HORIZONTAL_SCROLL);
    if (inner) inner.scrollLeft = saved.innerLeft;
    const row = container.querySelector<HTMLAnchorElement>(`[data-agent-work-task="${CSS.escape(saved.taskId)}"]`);
    (row ?? container).focus({ preventScroll: true });
  }, [scope, showingList, taskId]);

  return (
    <SectionLayout
      space="work"
      title={t("agentWork.title")}
      // #294: the full activity page is its own destination, so it shows only the space group.
      groups={
        showingActivity
          ? []
          : [
              {
                entries: [
                  { key: "all", label: t("agentWork.all"), href: agentWorkHref(), current: !path, count: tasks.length },
                  {
                    key: "waiting",
                    label: t("agentWork.waiting"),
                    href: agentWorkHref("waiting"),
                    current: filtered,
                    count: waiting.length,
                  },
                ],
              },
            ]
      }
    >
      <div className="agent-work-view">
        <PageHead
          title={t(
            showingActivity
              ? "agentDock.activity"
              : creating
                ? "agentWork.newTask"
                : filtered
                  ? "agentWork.waiting"
                  : "agentWork.title",
          )}
          actions={
            work.data?.available &&
            !creating && (
              <>
                {!taskId && !showingActivity && (
                  <>
                    {searching ? (
                      <label className="board-search">
                        <WorkbenchIcon name="search" />
                        <span className="sr-only">{t("workDisplay.searchTasks")}</span>
                        <input
                          type="search"
                          value={search}
                          placeholder={t("workDisplay.searchPlaceholder")}
                          autoFocus
                          onChange={(event) => setSearch(event.target.value)}
                          onKeyDown={(event) => {
                            if (event.key !== "Escape") return;
                            setSearch("");
                            setSearching(false);
                          }}
                          onBlur={() => {
                            if (!search) setSearching(false);
                          }}
                        />
                      </label>
                    ) : (
                      <Button
                        unstyled
                        className="icon-button"
                        aria-label={t("workDisplay.searchTasks")}
                        title={t("workDisplay.searchTasks")}
                        onClick={() => setSearching(true)}
                      >
                        <WorkbenchIcon name="search" />
                      </Button>
                    )}
                  </>
                )}
                {!taskId && !showingActivity && filterGroups.length > 0 && (
                  <Menu
                    label={
                      activeFilterCount
                        ? t("researchBoard.filter.active", { count: activeFilterCount })
                        : t("researchBoard.filter.label")
                    }
                    triggerClassName="button board-control"
                    dataCurrent={activeFilterCount > 0}
                    placement="bottom-end"
                    trigger={
                      <>
                        <WorkbenchIcon name="filter" />
                        {activeFilterCount
                          ? t("researchBoard.filter.active", { count: activeFilterCount })
                          : t("researchBoard.filter.label")}
                      </>
                    }
                    groups={filterGroups}
                  />
                )}
                {!taskId && !showingActivity && (
                  <WorkDisplayMenu
                    layout={layout}
                    onChange={setLayout}
                    options={displayOptions}
                    onOptionsChange={setDisplayOptions}
                    columns={taskTableColumns}
                  />
                )}
                {!taskId && !showingActivity && (
                  <SavedViewsMenu
                    views={savedViews.views}
                    currentState={currentViewState}
                    onSave={savedViews.save}
                    onApply={applySavedView}
                    onRename={savedViews.rename}
                    onTogglePin={savedViews.togglePin}
                    onMove={savedViews.move}
                    onDelete={savedViews.remove}
                  />
                )}
                <a className="button primary" href={agentWorkHref("new")}>
                  {t("agentWork.newTask")}
                </a>
              </>
            )
          }
        />
        {!taskId && !showingActivity && !creating && activeFilterCount > 0 && (
          <div className="board-chips" role="group" aria-label={t("researchBoard.chips.label")}>
            {search.trim() && (
              <span className="board-chip" key="search">
                {t("researchBoard.chips.search", { text: search.trim() })}
                <Button
                  unstyled
                  aria-label={t("researchBoard.chips.remove", {
                    label: t("researchBoard.chips.search", { text: search.trim() }),
                  })}
                  onClick={() => setSearch("")}
                >
                  <WorkbenchIcon name="cancel" />
                </Button>
              </span>
            )}
            {dateWindow !== "all" && (
              <span className="board-chip" key="date">
                {t("workDisplay.dateChip", { range: t(`workDisplay.dateWindows.${dateWindow}`) })}
                <Button
                  unstyled
                  aria-label={t("researchBoard.chips.remove", {
                    label: t("workDisplay.dateChip", { range: t(`workDisplay.dateWindows.${dateWindow}`) }),
                  })}
                  onClick={() => setDateWindow("all")}
                >
                  <WorkbenchIcon name="cancel" />
                </Button>
              </span>
            )}
            {[...modeFilters].map((mode) => {
              const label = `${t("agentWork.taskType")}: ${modeLabels.get(mode) ?? mode}`;
              return (
                <span className="board-chip" key={`mode:${mode}`}>
                  {label}
                  <Button
                    unstyled
                    aria-label={t("researchBoard.chips.remove", { label })}
                    onClick={() => toggleModeFilter(mode)}
                  >
                    <WorkbenchIcon name="cancel" />
                  </Button>
                </span>
              );
            })}
            {[...statusFilters].map((status) => {
              const label = t("researchBoard.chips.status", { status: statusLabels.get(status) ?? status });
              return (
                <span className="board-chip" key={`status:${status}`}>
                  {label}
                  <Button
                    unstyled
                    aria-label={t("researchBoard.chips.remove", { label })}
                    onClick={() => toggleStatusFilter(status)}
                  >
                    <WorkbenchIcon name="cancel" />
                  </Button>
                </span>
              );
            })}
            {[...agentFilters].map((agent) => {
              const label = `${t("workDisplay.agentFilter")}: ${agent}`;
              return (
                <span className="board-chip" key={`agent:${agent}`}>
                  {label}
                  <Button
                    unstyled
                    aria-label={t("researchBoard.chips.remove", { label })}
                    onClick={() => toggleAgentFilter(agent)}
                  >
                    <WorkbenchIcon name="cancel" />
                  </Button>
                </span>
              );
            })}
            <Button unstyled className="link-button" onClick={clearFilters}>
              {t("workDisplay.clearFilters")}
            </Button>
          </div>
        )}
        <div className="agent-work-scroll" key={sub} ref={scroll} tabIndex={-1}>
          {showingActivity ? (
            activity
          ) : work.isPending ? (
            <Empty>{t("common.loading")}</Empty>
          ) : work.isError && !work.data ? (
            <div className="page-body">
              <p className="project-entry-status" role="alert">
                {t("agentWork.errors.load")}
              </p>
              <div className="project-entry-buttons">
                <Button unstyled className="button" onClick={() => void work.refetch()}>
                  {t("agentWork.retry")}
                </Button>
              </div>
            </div>
          ) : !work.data?.available ? (
            // #328: name the cause and offer the upgrade where the app can run it.
            <EmptyState
              title={t("agentWork.unavailableTitle")}
              reason={t(upgrade ? "agentWork.unavailable" : "agentWork.unavailableBrowser")}
              action={
                upgrade
                  ? { label: t("composer.upgrade"), onClick: upgrade }
                  : { label: t("agentWork.retry"), onClick: () => void work.refetch() }
              }
            />
          ) : creating && target === "delivery" && !predecessor ? (
            <Empty>{t("agentWork.errors.predecessor")}</Empty>
          ) : creating ? (
            <NewAgentWork
              key={`${session}/${sub}`}
              session={session}
              agentId={target === "agent" ? originId : undefined}
              predecessor={predecessor}
              candidates={candidates}
            />
          ) : taskId ? (
            <AgentWorkDetail
              key={`${session}/${taskId}`}
              session={session}
              id={taskId}
              tasks={tasks}
              returnToWaiting={returnToWaiting}
            />
          ) : visible.length > 0 ? (
            <AgentWorkRows
              key={`${session}/${layout}`}
              tasks={visible}
              layout={layout}
              group={displayOptions.group}
              hiddenColumns={displayOptions.hiddenColumns}
              selection={selection}
              taskLink={taskLink}
              label={t(filtered ? "agentWork.waiting" : "agentWork.all")}
            />
          ) : activeFilterCount > 0 ? (
            <EmptyState
              title={t("workDisplay.noMatches")}
              reason=""
              action={{ label: t("workDisplay.clearFilters"), onClick: clearFilters }}
            />
          ) : filtered ? (
            <EmptyState
              title={t("agentWork.emptyWaiting")}
              reason={t("agentWork.emptyWaitingReason")}
              action={{ label: t("agentWork.showAll"), href: agentWorkHref() }}
            />
          ) : (
            <EmptyState
              title={t("agentWork.empty")}
              reason={t("agentWork.emptyReason")}
              action={{ label: t("agentWork.newTask"), href: agentWorkHref("new") }}
              extra={
                proofRunCounts && (proofRunCounts.running > 0 || proofRunCounts.queued > 0) ? (
                  <>
                    <p className="empty-state-reason">
                      {t("agentWork.proofRunsNote", {
                        running: proofRunCounts.running,
                        queued: proofRunCounts.queued,
                      })}
                    </p>
                    <div className="project-entry-buttons">
                      <a className="button" href={destinationHref("claims")}>
                        {t("agentWork.openClaims")}
                      </a>
                      <a className="button" href={destinationHref("team", "jobs")}>
                        {t("agentWork.openJobs")}
                      </a>
                    </div>
                  </>
                ) : undefined
              }
            />
          )}
        </div>
      </div>
    </SectionLayout>
  );
}

function AgentWorkRows({
  tasks,
  layout,
  group,
  hiddenColumns,
  label,
  selection,
  taskLink,
}: {
  tasks: AgentWorkSummary[];
  layout: WorkLayout;
  group: WorkDisplayOptions["group"];
  hiddenColumns: string[];
  label: string;
  selection: ReturnType<typeof useWorkItemSelection>;
  taskLink: (id: string) => {
    href: string;
    "data-agent-work-task": string;
    onClick: (event: MouseEvent<HTMLAnchorElement>) => void;
  };
}) {
  const { t, i18n } = useTranslation();
  const work = useWork();
  const taskById = new Map(tasks.map((task) => [task.id, task]));
  const taskBatchActions: BatchAction[] = work
    ? [
        {
          id: "pin",
          label: t("workSelection.pin"),
          execute: (ids) => {
            const toPin = ids.filter((id) => !work.isRecordPinned("task", id));
            for (const id of toPin) work.toggleRecordPin("task", id, taskById.get(id)?.title ?? null);
            return {
              outcomes: ids.map((id) =>
                toPin.includes(id)
                  ? { id, label: taskById.get(id)?.title ?? id, status: "succeeded" as const }
                  : { id, label: taskById.get(id)?.title ?? id, status: "skipped" as const },
              ),
              undo: () => {
                for (const id of toPin) work.toggleRecordPin("task", id, taskById.get(id)?.title ?? null);
              },
            };
          },
        },
        {
          id: "unpin",
          label: t("workSelection.unpin"),
          execute: (ids) => {
            const toUnpin = ids.filter((id) => work.isRecordPinned("task", id));
            for (const id of toUnpin) work.toggleRecordPin("task", id, taskById.get(id)?.title ?? null);
            return {
              outcomes: ids.map((id) =>
                toUnpin.includes(id)
                  ? { id, label: taskById.get(id)?.title ?? id, status: "succeeded" as const }
                  : { id, label: taskById.get(id)?.title ?? id, status: "skipped" as const },
              ),
              undo: () => {
                for (const id of toUnpin) work.toggleRecordPin("task", id, taskById.get(id)?.title ?? null);
              },
            };
          },
        },
      ]
    : [];
  const taskLinkUrl = (id: string) => `${window.location.origin}/${destinationHref("agent-work", id)}`;
  const checkbox = (task: AgentWorkSummary) => (
    <WorkSelectionCheckbox id={task.id} title={task.title} selection={selection} />
  );
  const taskDate = (task: AgentWorkSummary) => (
    <time className="agent-work-secondary" dateTime={task.updated_at}>
      {timeText(i18n.language, task.updated_at, true)}
    </time>
  );
  const described = tasks.map((task) => ({ task, info: describeAgentTask(t, task) }));

  if (layout === "board") {
    const statuses = new Set([...BOARD_STATES, ...described.map(({ info }) => info.displayStatus)]);
    return (
      <div className="board work-display-board" aria-label={label}>
        {[...statuses].map((status) => {
          const rows = described.filter(({ info }) => info.displayStatus === status);
          if (!rows.length) return null;
          return (
            <WorkStatusColumn
              key={status}
              label={rows[0]!.info.stateLabel}
              count={rows.length}
              kind="task"
              value={status}
            >
              {rows.map(({ task, info }) => (
                <article className="board-card" key={task.id} data-live={status === "running"}>
                  <a className="board-card-toggle work-display-task" {...taskLink(task.id)}>
                    <strong className="title">{info.what}</strong>
                    <span className="meta">
                      {info.actor} · {info.kindLabel}
                    </span>
                    {taskDate(task)}
                  </a>
                </article>
              ))}
            </WorkStatusColumn>
          );
        })}
      </div>
    );
  }

  const grouped = (() => {
    if (group === "none") return null;
    const buckets = new Map<string, { label: string; rows: typeof described }>();
    for (const item of described) {
      const key =
        group === "status" ? item.info.displayStatus : group === "agent" ? item.info.actor : item.info.kindLabel;
      const bucketLabel =
        group === "status" ? item.info.stateLabel : group === "agent" ? item.info.actor : item.info.kindLabel;
      const existing = buckets.get(key);
      if (existing) existing.rows.push(item);
      else buckets.set(key, { label: bucketLabel, rows: [item] });
    }
    return [...buckets.entries()];
  })();

  if (layout === "table") {
    const showStatus = !hiddenColumns.includes("status");
    const showAgent = !hiddenColumns.includes("agent");
    const showMode = !hiddenColumns.includes("mode");
    const showUpdated = !hiddenColumns.includes("updated");
    const tableColumns = [
      t("agentWork.taskTitle"),
      ...(showStatus ? [t("workDisplay.status")] : []),
      ...(showAgent ? [t("agentWork.agent")] : []),
      ...(showMode ? [t("agentWork.taskType")] : []),
      ...(showUpdated ? [t("agentWork.updated")] : []),
    ];
    const tableColumnKeys = [
      "title",
      ...(showStatus ? ["status"] : []),
      ...(showAgent ? ["agent"] : []),
      ...(showMode ? ["mode"] : []),
      ...(showUpdated ? ["updated"] : []),
    ];
    const renderRows = (rows: typeof described) =>
      rows.map(({ task, info }) => (
        <tr key={task.id} data-work-selected={selection.contains(task.id)}>
          <td className="work-selection-cell">{checkbox(task)}</td>
          <th scope="row">
            <a className="work-display-name" {...taskLink(task.id)}>
              {info.what}
            </a>
          </th>
          {showStatus && (
            <td>
              <AgentTaskStatus info={info} />
            </td>
          )}
          {showAgent && <td>{info.actor}</td>}
          {showMode && <td>{info.kindLabel}</td>}
          {showUpdated && <td>{taskDate(task)}</td>}
        </tr>
      ));
    return (
      <WorkSelectionArea label={label} selection={selection} linkForId={taskLinkUrl} batchActions={taskBatchActions}>
        <WorkTable
          label={label}
          selectionLabel={t("workSelection.column")}
          columns={tableColumns}
          columnKeys={tableColumnKeys}
          widthKey="agent-work"
        >
          {grouped
            ? grouped
                .map(([key, bucket]) => (
                  <tr key={`group:${key}`} className="work-display-group-row">
                    <th colSpan={tableColumns.length + 1} scope="colgroup">
                      {bucket.label} ({bucket.rows.length})
                    </th>
                  </tr>
                ))
                .flatMap((header, index) => [header, ...renderRows(grouped[index]![1].rows)])
            : renderRows(described)}
        </WorkTable>
      </WorkSelectionArea>
    );
  }

  const renderListItems = (rows: typeof described) =>
    rows.map(({ task, info }) => (
      <li className="work-selection-row" key={task.id} data-work-selected={selection.contains(task.id)}>
        {checkbox(task)}
        <a className="work-selection-row-content" {...taskLink(task.id)}>
          <strong>{info.what}</strong>
          <AgentTaskStatus info={info} />
          <span className="agent-work-secondary">
            {info.actor} · {info.kindLabel}
          </span>
          {taskDate(task)}
        </a>
      </li>
    ));

  return (
    <WorkSelectionArea label={label} selection={selection} linkForId={taskLinkUrl} batchActions={taskBatchActions}>
      <div className="page-body">
        {grouped ? (
          grouped.map(([key, bucket]) => (
            <section key={key} aria-label={bucket.label}>
              <h2 className="work-display-group-heading">
                {bucket.label} <span>({bucket.rows.length})</span>
              </h2>
              <ul className="agent-work-list" role="list" aria-label={bucket.label}>
                {renderListItems(bucket.rows)}
              </ul>
            </section>
          ))
        ) : (
          <ul className="agent-work-list" role="list" aria-label={label}>
            {renderListItems(described)}
          </ul>
        )}
      </div>
    </WorkSelectionArea>
  );
}
