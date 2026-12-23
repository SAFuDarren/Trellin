import { useLayoutEffect, useRef, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { canManageAgentWork, useAgentWork, type AgentWorkSummary } from "../api/agentWork";
import { Button } from "../ui/Button";
import { EmptyState } from "../components/EmptyState";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import {
  WorkDisplayMenu,
  WorkStatusColumn,
  WorkTable,
  useWorkLayout,
  type WorkLayout,
} from "../components/WorkDisplay";
import { WorkSelectionArea, WorkSelectionCheckbox, useWorkItemSelection } from "../components/WorkItemSelection";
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
  const visible = listFilter ? waiting : tasks;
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
                {!taskId && !showingActivity && <WorkDisplayMenu layout={layout} onChange={setLayout} />}
                <a className="button primary" href={agentWorkHref("new")}>
                  {t("agentWork.newTask")}
                </a>
              </>
            )
          }
        />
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
              selection={selection}
              taskLink={taskLink}
              label={t(filtered ? "agentWork.waiting" : "agentWork.all")}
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
  label,
  selection,
  taskLink,
}: {
  tasks: AgentWorkSummary[];
  layout: WorkLayout;
  label: string;
  selection: ReturnType<typeof useWorkItemSelection>;
  taskLink: (id: string) => {
    href: string;
    "data-agent-work-task": string;
    onClick: (event: MouseEvent<HTMLAnchorElement>) => void;
  };
}) {
  const { t, i18n } = useTranslation();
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

  if (layout === "table") {
    return (
      <WorkSelectionArea label={label} selection={selection}>
        <WorkTable
          label={label}
          selectionLabel={t("workSelection.column")}
          columns={[
            t("agentWork.taskTitle"),
            t("workDisplay.status"),
            t("agentWork.agent"),
            t("agentWork.taskType"),
            t("agentWork.updated"),
          ]}
        >
          {described.map(({ task, info }) => (
            <tr key={task.id} data-work-selected={selection.contains(task.id)}>
              <td className="work-selection-cell">{checkbox(task)}</td>
              <th scope="row">
                <a className="work-display-name" {...taskLink(task.id)}>
                  {info.what}
                </a>
              </th>
              <td>
                <AgentTaskStatus info={info} />
              </td>
              <td>{info.actor}</td>
              <td>{info.kindLabel}</td>
              <td>{taskDate(task)}</td>
            </tr>
          ))}
        </WorkTable>
      </WorkSelectionArea>
    );
  }

  return (
    <WorkSelectionArea label={label} selection={selection}>
      <div className="page-body">
        <ul className="agent-work-list" role="list" aria-label={label}>
          {described.map(({ task, info }) => (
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
          ))}
        </ul>
      </div>
    </WorkSelectionArea>
  );
}
