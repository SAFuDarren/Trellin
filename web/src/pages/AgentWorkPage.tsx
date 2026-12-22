import { useEffect, useLayoutEffect, useRef, useState, type FormEvent, type MouseEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { TFunction } from "i18next";
import {
  AGENT_WORK_MODES,
  canManageAgentWork,
  useAgentWork,
  useAgentWorkActions,
  useAgentWorkTask,
  type AgentWorkDecision,
  type AgentWorkMode,
  type AgentWorkPreview,
  type AgentWorkRequest,
  type AgentWorkRetryPreview,
  type AgentWorkSummary,
  type AgentWorkTask,
} from "../api/agentWork";
import { reviewedPatchTask, useSquadRun } from "../api/squadRuns";
import { RunAssignments } from "../components/SquadRunTimeline";
import { ApiError } from "../api/client";
import { useTeamAgents } from "../api/teamAgents";
import { EmptyState } from "../components/EmptyState";
import { Chevron } from "../components/Icons";
import { Picker } from "../components/FloatingControls";
import { TeamAgentAvatar } from "../components/TeamAgentAvatar";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { projectLabel, useDesktopProjectList } from "../components/SidebarProjects";
import {
  WorkDisplayMenu,
  WorkStatusColumn,
  WorkTable,
  useWorkLayout,
  type WorkLayout,
} from "../components/WorkDisplay";
import { WorkSelectionArea, WorkSelectionCheckbox, useWorkItemSelection } from "../components/WorkItemSelection";
import { squadRunHref } from "../shell/route";
import { destinationHref } from "../shell/spaces";
import { readResultsTaskOrigin, returnToResults } from "../shell/resultsReturn";
import { canNavigateWork, useWork } from "../shell/workContext";
import { describeAgentTask, type AgentTaskDescription } from "../shell/workDescriptions";
import { StatusMark } from "../ui/StatusMark";
import { desktopProjectName, desktopProjectUpgrade } from "../workbench/desktop";
import { harnessName, timeText } from "../workbench/text";
import { ResearchIssuesPage } from "./ResearchIssuesPage";
import "../styles/project-entry.css";
import "../styles/agent-work.css";

const TASK_ID = /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
const SHA = /^(?:[0-9a-f]{40}|[0-9a-f]{64})$/;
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
const agentWorkHref = (path = "") => destinationHref("agent-work", path);
const agentTaskHref = (id: string, fromWaiting: boolean) => agentWorkHref(fromWaiting ? `${id}/waiting` : id);
const LIST_HORIZONTAL_SCROLL = ".work-display-board, .table-wrap";

type WorkListPosition = {
  scope: string;
  taskId: string;
  top: number;
  left: number;
  innerLeft: number;
};
const eligibleInput = (task: AgentWorkSummary) =>
  canManageAgentWork(task) && task.delivery_sha256 && ["delivered", "accepted"].includes(task.status);
function workError(t: TFunction, error: unknown, fallback: string) {
  const code = error instanceof ApiError ? (error.code ?? error.message) : typeof error === "string" ? error : "";
  const key = code.startsWith("connection.") ? `errors.${code}` : `agentWork.errors.${code.split(".").at(-1)}`;
  return t(key, { defaultValue: t(`agentWork.errors.${fallback}`) });
}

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
                <button type="button" className="button" onClick={() => void work.refetch()}>
                  {t("agentWork.retry")}
                </button>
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

function AgentTaskStatus({ info }: { info: AgentTaskDescription }) {
  return (
    <span className="agent-work-state">
      <StatusMark kind="task" value={info.displayStatus} />
      {info.stateLabel}
    </span>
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

type Draft = {
  agent_id: string;
  mode: AgentWorkMode;
  title: string;
  instructions: string;
  criteria: string;
  checkout: string;
  revision: string;
  files: string;
  predecessor_id: string;
};

function NewAgentWork({
  session,
  agentId,
  predecessor,
  candidates,
}: {
  session: string;
  agentId?: string;
  predecessor?: AgentWorkSummary;
  candidates: AgentWorkSummary[];
}) {
  const { t } = useTranslation();
  const actions = useAgentWorkActions(session);
  const agents = useTeamAgents(session);
  const [taskId] = useState(() => crypto.randomUUID());
  const [draft, setDraft] = useState<Draft>({
    agent_id: agentId ?? "",
    mode: predecessor ? "review" : "implement",
    title: predecessor ? t("agentWork.reviewTitle", { title: predecessor.title }) : "",
    instructions: "",
    criteria: "",
    checkout: "",
    revision: "",
    files: "",
    predecessor_id: predecessor?.id ?? "",
  });
  const [prepared, setPrepared] = useState<{ request: AgentWorkRequest; approval: AgentWorkPreview } | null>(null);
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState("");
  const busy = useRef(false);
  const requiresSource = draft.mode === "implement";
  const chosenAgent = agents.data?.agents.find((agent) => agent.id === draft.agent_id);
  const chosenDelivery = candidates.find((candidate) => candidate.id === draft.predecessor_id);
  const selectionIncomplete = !chosenAgent || (draft.mode === "review" && !predecessor && !chosenDelivery);

  function update(values: Partial<Draft>) {
    setDraft((current) => ({ ...current, ...values }));
    setNotice("");
  }

  async function preview(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy.current || selectionIncomplete) return;
    const files = draft.files
      .split("\n")
      .map((path) => path.trim())
      .filter(Boolean);
    const request: AgentWorkRequest = {
      task_id: taskId,
      agent_id: draft.agent_id,
      mode: draft.mode,
      title: draft.title.trim(),
      instructions: draft.instructions.trim(),
      criteria: draft.criteria.trim(),
      ...(requiresSource ? { checkout: draft.checkout.trim(), revision: draft.revision.trim(), files } : {}),
      ...(draft.mode === "review" ? { predecessor_id: draft.predecessor_id } : {}),
    };
    if (
      !request.title ||
      !request.instructions ||
      !request.criteria ||
      (draft.mode === "review" && !request.predecessor_id) ||
      (requiresSource &&
        (!request.checkout || !SHA.test(request.revision ?? "") || files.length === 0 || files.length > 12))
    ) {
      setNotice(t("agentWork.errors.invalid"));
      return;
    }
    busy.current = true;
    setPending(true);
    setNotice("");
    try {
      const approval = await actions.preview(request);
      setPrepared({ request, approval });
    } catch (error) {
      setNotice(workError(t, error, "preview"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  async function start() {
    if (!prepared || busy.current) return;
    busy.current = true;
    setPending(true);
    setNotice("");
    try {
      const task = await actions.start(prepared.request, prepared.approval);
      window.location.hash = agentWorkHref(task.id);
    } catch (error) {
      setNotice(workError(t, error, "start"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  function edit() {
    setPrepared(null);
    setNotice("");
  }

  if (agents.isPending) return <Empty>{t("common.loading")}</Empty>;
  if (agents.isError) {
    return (
      <div className="page-body agent-work-body">
        <p className="project-entry-status" role="alert">
          {t("teamAgents.listFailed")}
        </p>
        <div className="project-entry-buttons">
          <button type="button" className="button" onClick={() => void agents.refetch()}>
            {t("agentWork.retry")}
          </button>
        </div>
      </div>
    );
  }
  if (!agents.data.agents.length) {
    return (
      <div className="page-body agent-work-body">
        <p>{t("agentWork.noAgents")}</p>
        <div className="project-entry-buttons">
          <a className="button" href={destinationHref("team", "agents")}>
            {t("agentWork.openTeam")}
          </a>
        </div>
      </div>
    );
  }
  return (
    <div className="page-body agent-work-body">
      {notice && (
        <p className="project-entry-status" role="alert">
          {notice}
        </p>
      )}
      {prepared ? (
        <AgentWorkApproval
          approval={prepared.approval}
          checkout={prepared.request.checkout}
          pending={pending}
          onBack={edit}
          onStart={start}
        />
      ) : (
        <form className="project-entry-form" onSubmit={(event) => void preview(event)}>
          {predecessor && (
            <p className="page-note">
              {t("agentWork.reviewing")}{" "}
              <a className="text-link" href={agentWorkHref(predecessor.id)}>
                {predecessor.title}
              </a>
            </p>
          )}
          <div className="project-entry-columns">
            <div className="project-entry-field">
              <label htmlFor="work-agent-picker">{t("agentWork.agent")}</label>
              <Picker
                label={t("agentWork.agent")}
                triggerId="work-agent-picker"
                triggerClassName="project-entry-picker"
                trigger={chosenAgent?.name ?? t("agentWork.chooseAgent")}
                value={draft.agent_id}
                disabled={pending}
                searchLabel={t("agentWork.searchAgents")}
                emptyLabel={t("picker.noMatches")}
                groups={[
                  {
                    options: agents.data.agents.map((agent) => ({
                      id: agent.id,
                      label: agent.name,
                      icon: <TeamAgentAvatar avatar={agent.avatar} name={agent.name} />,
                      detail: agent.description || undefined,
                    })),
                  },
                ]}
                onSelect={(agent_id) => {
                  if (agent_id !== draft.agent_id) update({ agent_id });
                }}
              />
            </div>
            {!predecessor && (
              <label>
                {t("agentWork.taskType")}
                <select value={draft.mode} onChange={(event) => update({ mode: event.target.value as AgentWorkMode })}>
                  {AGENT_WORK_MODES.map((mode) => (
                    <option key={mode} value={mode}>
                      {t(`agentWork.mode.${mode}`)}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
          {draft.mode === "review" && !predecessor && (
            <div className="project-entry-field">
              <label htmlFor="work-delivery-picker">{t("agentWork.inputDelivery")}</label>
              <Picker
                label={t("agentWork.inputDelivery")}
                triggerId="work-delivery-picker"
                triggerClassName="project-entry-picker"
                trigger={
                  chosenDelivery?.title ?? t(candidates.length ? "agentWork.chooseDelivery" : "agentWork.noDeliveries")
                }
                value={draft.predecessor_id}
                disabled={pending || !candidates.length}
                searchLabel={t("agentWork.searchDeliveries")}
                emptyLabel={t("picker.noMatches")}
                groups={[
                  {
                    options: candidates.map((candidate) => ({
                      id: candidate.id,
                      label: candidate.title,
                      detail: candidate.agent_name,
                    })),
                  },
                ]}
                onSelect={(predecessor_id) => {
                  if (predecessor_id !== draft.predecessor_id) update({ predecessor_id });
                }}
              />
            </div>
          )}
          <label>
            {t("agentWork.taskTitle")}
            <input
              required
              maxLength={160}
              value={draft.title}
              onChange={(event) => update({ title: event.target.value })}
            />
          </label>
          <label>
            {t("agentWork.instructions")}
            <textarea
              rows={4}
              required
              maxLength={6000}
              value={draft.instructions}
              onChange={(event) => update({ instructions: event.target.value })}
            />
          </label>
          <label>
            {t("agentWork.criteria")}
            <textarea
              rows={2}
              required
              maxLength={4000}
              value={draft.criteria}
              onChange={(event) => update({ criteria: event.target.value })}
            />
          </label>
          {requiresSource && (
            <>
              <div className="project-entry-columns">
                <label>
                  {t("agentWork.checkout")}
                  <input
                    required
                    maxLength={400}
                    placeholder="inputs/example"
                    value={draft.checkout}
                    onChange={(event) => update({ checkout: event.target.value })}
                  />
                </label>
                <label>
                  {t("agentWork.baseRevision")}
                  <input
                    required
                    maxLength={64}
                    spellCheck={false}
                    value={draft.revision}
                    onChange={(event) => update({ revision: event.target.value })}
                  />
                </label>
              </div>
              <label>
                {t("agentWork.files")}
                <textarea
                  rows={3}
                  required
                  spellCheck={false}
                  value={draft.files}
                  onChange={(event) => update({ files: event.target.value })}
                />
              </label>
              <p className="page-note">{t("agentWork.sourceHint")}</p>
            </>
          )}
          <div className="project-entry-buttons">
            <button type="submit" className="button primary" disabled={pending || selectionIncomplete}>
              {t(pending ? "common.loading" : "agentWork.preview")}
            </button>
          </div>
        </form>
      )}
    </div>
  );
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === "object" && !Array.isArray(value);
}

// Read the server's exact snapshot for both an initial approval and a retry.
function readOutgoing(outgoing: string) {
  let message: unknown;
  try {
    message = JSON.parse(outgoing);
  } catch {
    return "text";
  }
  if (!isRecord(message) || !isRecord(message.user) || typeof message.system !== "string") return null;
  const { title, instructions, criteria, role_instructions: role, inputs } = message.user;
  if (
    typeof title !== "string" ||
    typeof instructions !== "string" ||
    typeof criteria !== "string" ||
    typeof role !== "string" ||
    !isRecord(inputs)
  )
    return null;

  const files: [string, string][] = [];
  let previous = null;
  let extra = Object.keys(message).length > 2 || Object.keys(message.user).length > 5;
  if (isRecord(inputs.files) && typeof inputs.revision === "string") {
    for (const [name, content] of Object.entries(inputs.files)) {
      if (typeof content !== "string") return null;
      files.push([name, content]);
    }
    extra ||= Object.keys(inputs).length > 2;
  } else if (isRecord(inputs.predecessor)) {
    const { title, delivery, ...metadata } = inputs.predecessor;
    if (typeof title !== "string" || !isRecord(delivery)) return null;
    const { summary, body, checks, kind, ...fields } = delivery;
    if (
      typeof summary !== "string" ||
      typeof body !== "string" ||
      !Array.isArray(checks) ||
      !checks.every((check) => typeof check === "string")
    )
      return null;
    previous = { title, summary, body, checks };
    extra ||=
      Object.keys(inputs).length > 1 ||
      Object.keys(fields).length > 0 ||
      Object.keys(metadata).some((key) => !["revision", "sha256", "id"].includes(key)) ||
      typeof kind !== "string" ||
      !["patch", "review", "draft"].includes(kind);
  } else {
    extra ||= Object.keys(inputs).length > 0;
  }
  return { title, instructions, criteria, role, system: message.system, files, previous, extra };
}

function DeliveryContent({
  delivery,
}: {
  delivery: Pick<NonNullable<AgentWorkTask["delivery"]>, "summary" | "body" | "checks">;
}) {
  const { t } = useTranslation();
  return (
    <>
      {delivery.summary && <p>{delivery.summary}</p>}
      {delivery.body && (
        <pre tabIndex={0} aria-label={t("agentWork.delivery")} className="code-block agent-work-payload">
          {delivery.body}
        </pre>
      )}
      {delivery.checks.length > 0 && (
        <>
          <h4>{t("agentWork.checks")}</h4>
          <ul className="agent-work-checks">
            {delivery.checks.map((check, index) => (
              <li key={index}>{t(`agentWork.check.${check}`, { defaultValue: check })}</li>
            ))}
          </ul>
        </>
      )}
    </>
  );
}

function OutgoingMessage({ outgoing }: { outgoing: string }) {
  const { t } = useTranslation();
  const message = readOutgoing(outgoing);
  if (message === "text") {
    return (
      <pre tabIndex={0} aria-label={t("agentWork.outgoing")} className="code-block agent-work-payload">
        {outgoing}
      </pre>
    );
  }
  const previous = message?.previous;
  return (
    <section className="agent-work-section">
      {message && (
        <>
          <h4>{message.title}</h4>
          <div className="stack">
            <p className="field-label">{t("agentWork.instructions")}</p>
            <p>{message.instructions}</p>
          </div>
          <div className="stack">
            <p className="field-label">{t("agentWork.criteria")}</p>
            <p>{message.criteria}</p>
          </div>
          {message.role && (
            <div className="stack">
              <p className="field-label">{t("reviewContent.role")}</p>
              <p>{message.role}</p>
            </div>
          )}
          {message.files.length > 0 && <h4>{t("agentWork.files")}</h4>}
          {message.files.map(([name, content]) => (
            <div key={name} className="stack">
              <strong>{name}</strong>
              <pre tabIndex={0} aria-label={name} className="code-block agent-work-payload">
                {content}
              </pre>
            </div>
          ))}
          {previous && (
            <>
              <p className="field-label">{t("agentWork.inputDelivery")}</p>
              <strong>{previous.title}</strong>
              <DeliveryContent delivery={previous} />
            </>
          )}
          <TechnicalDetails summary={t("reviewContent.system")}>
            <p>{message.system}</p>
          </TechnicalDetails>
        </>
      )}
      {(!message || message.extra) && (
        <p className="project-entry-status">{t(message ? "reviewContent.extra" : "reviewContent.unknown")}</p>
      )}
      <TechnicalDetails summary={t("reviewContent.original")}>
        <pre tabIndex={0} aria-label={t("reviewContent.original")} className="code-block agent-work-payload">
          {outgoing}
        </pre>
      </TechnicalDetails>
    </section>
  );
}

function AgentWorkApproval({
  approval,
  checkout,
  generation,
  pending,
  onBack,
  onStart,
}: {
  approval: AgentWorkPreview;
  checkout?: string | null;
  generation?: number;
  pending: boolean;
  onBack: () => void;
  onStart: () => Promise<void>;
}) {
  const { t } = useTranslation();
  const [approved, setApproved] = useState(false);
  const projects = useDesktopProjectList();
  const active = projects.data?.projects.find((project) => project.id.toLowerCase() === projects.data?.activeId);
  const projectName = (active && projectLabel(t, active)) ?? desktopProjectName() ?? t("projects.current");
  return (
    <form
      className="project-entry-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (approved && !pending) void onStart();
      }}
    >
      <h3>{t(generation ? "agentWork.retryPreview" : "agentWork.preview")}</h3>
      <dl className="facts">
        <dt>{t("agentWork.project")}</dt>
        <dd>{projectName}</dd>
        <dt>{t("agentWork.agent")}</dt>
        <dd>{approval.agent_name}</dd>
        <dt>{t("reviewContent.destination")}</dt>
        <dd>{t(approval.external ? "reviewContent.external" : "reviewContent.private")}</dd>
        <dt>{t("agentWork.runtime")}</dt>
        <dd>
          {harnessName(approval.provider)} · {approval.model}
        </dd>
        {generation && (
          <>
            <dt>{t("agentWork.attempt")}</dt>
            <dd>{generation}</dd>
          </>
        )}
        <dt>{t("agentWork.tools")}</dt>
        <dd>
          {approval.tools.length
            ? approval.tools.map((tool) => t(`agentWork.tool.${tool}`, { defaultValue: tool })).join(", ")
            : t("agentWork.noTools")}
        </dd>
        {approval.limits && (
          <>
            <dt>{t("agentWork.timeLimit")}</dt>
            <dd>{t("agentWork.seconds", { count: approval.limits.wall_seconds })}</dd>
            {approval.limits.output_token_limit_enforced && (
              <>
                <dt>{t("agentWork.outputTokens")}</dt>
                <dd>{approval.limits.max_output_tokens.toLocaleString()}</dd>
              </>
            )}
          </>
        )}
      </dl>
      <TechnicalDetails>
        <dl className="facts">
          <dt>{t("reviewContent.workspace")}</dt>
          <dd className="mono">{approval.workspace_id}</dd>
          {checkout && (
            <>
              <dt>{t("agentWork.checkout")}</dt>
              <dd className="mono">{checkout}</dd>
            </>
          )}
          {approval.base_revision && (
            <>
              <dt>{t("agentWork.baseRevision")}</dt>
              <dd className="mono">{approval.base_revision}</dd>
            </>
          )}
          {approval.predecessor_sha256 && (
            <>
              <dt>{t("agentWork.inputDigest")}</dt>
              <dd className="mono">{approval.predecessor_sha256}</dd>
            </>
          )}
        </dl>
      </TechnicalDetails>
      <h4>{t("agentWork.outgoing")}</h4>
      <OutgoingMessage outgoing={approval.outgoing} />
      <label className="project-entry-check">
        <input
          type="checkbox"
          required
          checked={approved}
          disabled={pending}
          onChange={(event) => setApproved(event.target.checked)}
        />
        {t(approval.external ? "agentWork.authorizeExternal" : "agentWork.authorizeLocal")}
      </label>
      <div className="project-entry-buttons">
        <button type="button" className="button" disabled={pending} onClick={onBack}>
          {t(generation ? "common.cancel" : "agentWork.back")}
        </button>
        <button type="submit" className="button primary" disabled={pending || !approved}>
          {t(pending ? "common.loading" : generation ? "agentWork.startRetry" : "agentWork.start")}
        </button>
      </div>
    </form>
  );
}

function TaskAssignments({ session, task }: { session: string; task: AgentWorkTask }) {
  const { t } = useTranslation();
  const owner = task.squad_run!;
  const query = useSquadRun(session, owner.run_id);
  const step = query.data?.steps.find((step) => step.task_id === task.id && step.stage === owner.stage);
  if (!query.data || !step)
    return (
      <>
        <dt>{t(task.mode === "review" ? "teamSquads.roles.reviewer" : "teamSquads.roles.executor")}</dt>
        <dd>{task.agent_name}</dd>
      </>
    );
  const review =
    step.result_sha256 &&
    step.result_sha256 === task.delivery_sha256 &&
    query.data.steps.find(
      (candidate) =>
        candidate.predecessor_id === step.task_id &&
        candidate.predecessor_sha256 === step.result_sha256 &&
        (candidate.stage === "review" || candidate.stage === "review-rework"),
    );
  return (
    <>
      <RunAssignments run={query.data} />
      {reviewedPatchTask(query.data) === task.id && step.result_sha256 === task.delivery_sha256 && (
        <>
          <dt>{t("squadRun.reviewedPatch")}</dt>
          <dd>{t("squadRun.exportInstruction")}</dd>
        </>
      )}
      {review && (
        <>
          <dt>{t("agentWork.reviewHandoff")}</dt>
          <dd>
            <a href={agentWorkHref(review.task_id)}>
              {review.verdict ? t(`squadRun.verdict.${review.verdict}`) : t("agentWork.openReview")}
            </a>
          </dd>
        </>
      )}
    </>
  );
}

export function AgentWorkDetail({
  session,
  id,
  tasks,
  returnToWaiting = false,
}: {
  session: string;
  id: string;
  tasks: AgentWorkSummary[];
  returnToWaiting?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const work = useWork();
  const result = useAgentWorkTask(session, id);
  const pinned = work?.isRecordPinned("task", id) ?? false;
  const taskTitle = result.data?.title ?? tasks.find((entry) => entry.id === id)?.title ?? null;

  useEffect(() => {
    if (!work) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== "p" || !canNavigateWork(event)) return;
      event.preventDefault();
      work.toggleRecordPin("task", id, taskTitle);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [id, taskTitle, work]);

  if (result.isPending) return <Empty>{t("common.loading")}</Empty>;
  const task = result.data;
  if (!task)
    return (
      <div className="work-pin-missing">
        <EmptyState
          title={t("agentWork.errors.loadTask")}
          action={{ label: t("agentWork.showAll"), href: agentWorkHref() }}
        />
        {work && pinned && (
          /* trellin-native: no shared Button primitive yet (#226); unpin a missing task */
          <button
            type="button"
            className="button"
            aria-keyshortcuts="p"
            onClick={() => work.toggleRecordPin("task", id)}
          >
            {t("workPeek.unpin")}
          </button>
        )}
      </div>
    );
  const inputTitle = tasks.find((entry) => entry.id === task.predecessor_id)?.title;
  const canManage = canManageAgentWork(task);
  const canHandoff = task.delivery && task.mode !== "review" && eligibleInput(task);
  const resultsOrigin = readResultsTaskOrigin(id, session);
  return (
    <div className="page-body agent-work-body">
      <header className="agent-work-heading">
        <nav className="resource-path" aria-label={t("navigation.resourcePath")}>
          {resultsOrigin ? (
            <a
              className="resource-path-hop"
              href={resultsOrigin.returnHref}
              onClick={(event) => {
                if (
                  event.defaultPrevented ||
                  event.button !== 0 ||
                  event.metaKey ||
                  event.ctrlKey ||
                  event.shiftKey ||
                  event.altKey
                )
                  return;
                event.preventDefault();
                returnToResults(resultsOrigin);
              }}
            >
              {t("spaces.entries.results")}
            </a>
          ) : (
            <a className="resource-path-hop" href={agentWorkHref(returnToWaiting ? "waiting" : "")}>
              {t(returnToWaiting ? "agentWork.waiting" : "agentWork.all")}
            </a>
          )}
          <Chevron />
          {task.predecessor_id && (
            <>
              <a
                className="resource-path-hop"
                href={agentTaskHref(task.predecessor_id, returnToWaiting)}
                title={inputTitle}
              >
                {inputTitle || t("agentWork.openInput")}
              </a>
              <Chevron />
            </>
          )}
          <h3 className="resource-path-current" aria-current="page" title={task.title}>
            {task.title}
          </h3>
        </nav>
        <p role="status">
          <AgentTaskStatus info={describeAgentTask(t, task)} />
        </p>
        {work && (
          /* trellin-native: no shared Button primitive yet (#226); pin/unpin this task */
          <button
            type="button"
            className="button"
            aria-pressed={pinned}
            aria-keyshortcuts="p"
            onClick={() => work.toggleRecordPin("task", task.id, task.title)}
          >
            {t(pinned ? "workPeek.unpin" : "workPeek.pin")}
          </button>
        )}
        {task.squad_run && (
          <a className="button" href={squadRunHref(task.squad_run.run_id)}>
            {t("squadRun.openRun")}
          </a>
        )}
      </header>
      <dl className="facts">
        {task.squad_run ? (
          <TaskAssignments session={session} task={task} />
        ) : (
          <>
            <dt>{t("agentWork.agent")}</dt>
            <dd>{task.agent_name}</dd>
          </>
        )}
        <dt>{t("agentWork.taskType")}</dt>
        <dd>{t(`agentWork.mode.${task.mode}`)}</dd>
        {task.predecessor_id && (
          <>
            <dt>{t("agentWork.inputDelivery")}</dt>
            <dd>
              <a href={agentTaskHref(task.predecessor_id, returnToWaiting)} className="text-link">
                {inputTitle || t("agentWork.openInput")}
              </a>
            </dd>
          </>
        )}
        <dt>{t("agentWork.updated")}</dt>
        <dd>{timeText(i18n.language, task.updated_at, true)}</dd>
      </dl>
      {(task.base_revision || task.checkout || task.predecessor_sha256) && (
        <TechnicalDetails>
          <dl className="facts">
            {task.checkout && (
              <>
                <dt>{t("agentWork.checkout")}</dt>
                <dd className="mono">{task.checkout}</dd>
              </>
            )}
            {task.base_revision && (
              <>
                <dt>{t("agentWork.baseRevision")}</dt>
                <dd className="mono">{task.base_revision}</dd>
              </>
            )}
            {task.predecessor_sha256 && (
              <>
                <dt>{t("agentWork.inputDigest")}</dt>
                <dd className="mono">{task.predecessor_sha256}</dd>
              </>
            )}
          </dl>
        </TechnicalDetails>
      )}
      {task.error && (
        <p className="project-entry-status" role="alert">
          {workError(t, task.error, "run")}
        </p>
      )}
      {canManage && (task.status === "failed" || task.status === "interrupted") && (
        <AgentWorkRetry session={session} task={task} />
      )}
      {task.instructions && (
        <section className="agent-work-section">
          <h4>{t("agentWork.instructions")}</h4>
          <p>{task.instructions}</p>
        </section>
      )}
      {task.criteria && (
        <section className="agent-work-section">
          <h4>{t("agentWork.criteria")}</h4>
          <p>{task.criteria}</p>
        </section>
      )}
      {task.delivery && (
        <section className="agent-work-section">
          <h4>{t("agentWork.delivery")}</h4>
          <DeliveryContent delivery={task.delivery} />
          {task.delivery_sha256 && (
            <TechnicalDetails>
              <dl className="facts">
                <dt>{t("agentWork.deliveryDigest")}</dt>
                <dd className="mono">{task.delivery_sha256}</dd>
              </dl>
            </TechnicalDetails>
          )}
          {canHandoff && (
            <div className="project-entry-buttons">
              <a className="button" href={agentWorkHref("new/delivery/" + task.id)}>
                {t("agentWork.assignReview")}
              </a>
            </div>
          )}
        </section>
      )}
      {task.review && (
        <section className="agent-work-section">
          <h4>{t("agentWork.humanDecision")}</h4>
          <dl className="facts">
            <dt>{t(`agentWork.decision.${task.review.decision}`)}</dt>
            <dd>{timeText(i18n.language, task.review.reviewed_at, true)}</dd>
            <dt>{t("agentWork.reason")}</dt>
            <dd>{task.review.reason}</dd>
          </dl>
        </section>
      )}
      {canManage && task.status === "delivered" && task.delivery && task.delivery_sha256 && (
        <AgentWorkReview key={task.delivery_sha256} session={session} task={task} digest={task.delivery_sha256} />
      )}
    </div>
  );
}

function AgentWorkRetry({ session, task }: { session: string; task: AgentWorkTask }) {
  const { t } = useTranslation();
  const actions = useAgentWorkActions(session);
  const [request] = useState(() => ({ task_id: task.id, action_id: crypto.randomUUID() }));
  const [approval, setApproval] = useState<AgentWorkRetryPreview | null>(null);
  const [failure, setFailure] = useState("");
  const [pending, setPending] = useState(false);
  const busy = useRef(false);

  async function advance() {
    if (busy.current) return;
    busy.current = true;
    setPending(true);
    setFailure("");
    try {
      if (approval) await actions.retry(request, approval);
      else setApproval(await actions.retryPreview(request));
    } catch (error) {
      setFailure(workError(t, error, approval ? "start" : "preview"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  return (
    <section className="agent-work-section">
      {failure && (
        <p className="project-entry-status" role="alert">
          {failure}
        </p>
      )}
      {approval ? (
        <AgentWorkApproval
          approval={approval}
          checkout={task.checkout}
          generation={approval.generation}
          pending={pending}
          onBack={() => {
            setApproval(null);
            setFailure("");
          }}
          onStart={advance}
        />
      ) : (
        <div className="project-entry-buttons">
          <button type="button" className="button" disabled={pending} onClick={() => void advance()}>
            {t(pending ? "common.loading" : "agentWork.retryTask")}
          </button>
        </div>
      )}
    </section>
  );
}

function AgentWorkReview({ session, task, digest }: { session: string; task: AgentWorkTask; digest: string }) {
  const { t } = useTranslation();
  const actions = useAgentWorkActions(session);
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);
  const busy = useRef(false);
  const previous = useRef<{ decision: AgentWorkDecision; reason: string; id: string }>(null);

  async function decide(decision: AgentWorkDecision) {
    const clean = reason.trim();
    if (busy.current || !clean) return;
    if (previous.current?.decision !== decision || previous.current.reason !== clean)
      previous.current = { decision, reason: clean, id: crypto.randomUUID() };
    busy.current = true;
    setPending(true);
    setError("");
    try {
      await actions.review({
        task_id: task.id,
        action_id: previous.current.id,
        delivery_sha256: digest,
        decision,
        reason: clean,
      });
    } catch (cause) {
      setError(workError(t, cause, "review"));
    } finally {
      busy.current = false;
      setPending(false);
    }
  }
  return (
    <section className="project-entry-form decision" aria-label={t("agentWork.humanDecision")}>
      <label>
        {t("agentWork.reason")}
        <textarea
          rows={2}
          maxLength={2000}
          value={reason}
          onChange={(event) => {
            setReason(event.target.value);
            setError("");
          }}
        />
      </label>
      {error && <p role="alert">{error}</p>}
      <div className="project-entry-buttons">
        <button
          type="button"
          className="button primary"
          disabled={pending || !reason.trim()}
          onClick={() => void decide("accept")}
        >
          {t("agentWork.accept")}
        </button>
        <button
          type="button"
          className="button"
          disabled={pending || !reason.trim()}
          onClick={() => void decide("return")}
        >
          {t("agentWork.return")}
        </button>
      </div>
    </section>
  );
}
