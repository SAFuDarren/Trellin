import { Button } from "../ui/Button";
import { useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import type { ConversationSummary } from "../api/conversations";
import type { TeamAgent } from "../api/teamAgents";
import { Chevron } from "./Icons";
import { Picker } from "./FloatingControls";
import { PageHead } from "./SectionLayout";
import { TeamAgentAvatar } from "./TeamAgentAvatar";
import "../styles/project-entry.css";

export type EmployeeAssignmentState = {
  active: number;
  pending?: boolean;
  unavailable?: boolean;
};

function taskState(thread: ConversationSummary) {
  if (thread.running || thread.activity_state === "running") return "running";
  if (thread.activity_state === "queued") return "queued";
  if (thread.activity_state === "blocked") return "blocked";
  if (thread.latest_turn?.status === "failed" || thread.activity_state === "failed") return "failed";
  return undefined;
}

export function EmployeeStatus({
  tasks,
  assignments,
  chatsUnavailable = false,
  announce,
}: {
  tasks: ConversationSummary[];
  assignments?: EmployeeAssignmentState;
  chatsUnavailable?: boolean;
  announce?: boolean;
}) {
  const { t } = useTranslation();
  const running = tasks.filter((task) => taskState(task) === "running").length;
  const queued = tasks.filter((task) => taskState(task) === "queued").length;
  const blocked = tasks.filter((task) => taskState(task) === "blocked").length;
  const failed = tasks.filter((task) => taskState(task) === "failed").length;
  const parts: string[] = [];
  if (chatsUnavailable) {
    parts.push(t("employeeChats.chatsUnavailable"));
  } else {
    if (running) parts.push(t("employeeChats.running", { count: running }));
    if (queued) parts.push(t("employeeChats.queued", { count: queued }));
    if (blocked) parts.push(t("employeeChats.blocked", { count: blocked }));
    if (!running && !queued && !blocked) parts.push(t("employeeChats.idle"));
    if (failed) parts.push(t("employeeChats.failed", { count: failed }));
  }
  if (assignments && !assignments.pending) {
    if (assignments.unavailable) parts.push(t("employeeChats.assignmentsUnavailable"));
    else if (assignments.active > 0) parts.push(t("employeeChats.assignmentsActive", { count: assignments.active }));
  }
  return (
    <span className="employee-chat-status" role={announce ? "status" : undefined}>
      {parts.reduce((acc, part) => t("employeeChats.statusWithFailures", { status: acc, failed: part }))}
    </span>
  );
}

function TaskSwitcher({
  tasks,
  current,
  onSwitch,
  trigger,
}: {
  tasks: ConversationSummary[];
  current?: ConversationSummary;
  onSwitch: (threadId: string) => void;
  trigger: RefObject<HTMLButtonElement | null>;
}) {
  const { t } = useTranslation();
  return (
    <div className="employee-chat-switcher">
      <Picker
        label={current ? t("employeeChats.switchTaskTitle", { title: current.title }) : t("employeeChats.switchTask")}
        searchLabel={t("employeeChats.searchTasks")}
        emptyLabel={t("picker.noMatches")}
        triggerClassName="employee-chat-task-trigger"
        className="employee-chat-task-picker"
        triggerRef={trigger}
        value={current?.id}
        trigger={
          <>
            <span>{current?.title ?? t("employeeChats.switchTask")}</span>
            <Chevron />
          </>
        }
        groups={[
          {
            options: tasks.map((task) => {
              const state = taskState(task);
              return {
                id: task.id,
                label: task.title,
                detail: state
                  ? t(
                      state === "running"
                        ? "conversations.working"
                        : state === "queued"
                          ? "employeeChats.taskQueued"
                          : state === "blocked"
                            ? "employeeChats.taskBlocked"
                            : "conversations.lastSendFailed",
                    )
                  : undefined,
                current: task.id === current?.id,
                onSelect: () => {
                  if (task.id !== current?.id) onSwitch(task.id);
                },
              };
            }),
          },
        ]}
      />
    </div>
  );
}

export function EmployeeChatHeader({
  employee,
  tasks,
  assignments,
  current,
  actions,
  creating,
  listPending,
  listError,
  error,
  onShowCreate,
  onCreate,
  onSwitch,
  switcherRef,
}: {
  employee: TeamAgent;
  tasks: ConversationSummary[];
  assignments?: EmployeeAssignmentState;
  current?: ConversationSummary;
  actions: ReactNode;
  creating: boolean;
  listPending: boolean;
  listError: boolean;
  error?: string;
  onShowCreate: () => void;
  onCreate: (title: string) => Promise<boolean>;
  onSwitch: (threadId: string) => void;
  switcherRef: RefObject<HTMLButtonElement | null>;
}) {
  const { t } = useTranslation();
  const [title, setTitle] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const submitting = useRef(false);
  const dialogId = useId();
  const listUnavailable = listPending || listError;
  return (
    <>
      <PageHead
        className="employee-chat-head"
        heading={
          <div className="employee-chat-heading">
            <div className="employee-chat-path">
              <TeamAgentAvatar avatar={employee.avatar} name={employee.name} />
              <h2 title={employee.name}>{employee.name}</h2>
              {tasks.length > 0 && (
                <>
                  <Chevron />
                  <TaskSwitcher tasks={tasks} current={current} onSwitch={onSwitch} trigger={switcherRef} />
                </>
              )}
            </div>
            {!listPending && (
              <EmployeeStatus tasks={tasks} assignments={assignments} chatsUnavailable={listError} announce />
            )}
          </div>
        }
        actions={
          <>
            <Button
              unstyled
              type="button"
              className="button"
              disabled={creating || listUnavailable}
              onClick={() => {
                onShowCreate();
                setTitle("");
                dialog.current?.showModal();
              }}
            >
              {t("employeeChats.newTask")}
            </Button>
            {actions}
          </>
        }
      />
      <dialog
        className="project-entry employee-chat-dialog"
        ref={dialog}
        aria-labelledby={dialogId}
        onCancel={(event) => {
          if (submitting.current) event.preventDefault();
        }}
      >
        <header className="project-entry-head">
          <h2 id={dialogId}>{t("employeeChats.newTask")}</h2>
          <span className="project-entry-note">{employee.name}</span>
        </header>
        <form
          className="project-entry-body project-entry-form"
          onSubmit={(event) => {
            event.preventDefault();
            const taskName = title.trim();
            if (!taskName || submitting.current || creating) return;
            submitting.current = true;
            void onCreate(taskName).then((success) => {
              submitting.current = false;
              if (success) dialog.current?.close();
            });
          }}
        >
          <p className="project-entry-note">{t("employeeChats.newConversationHint")}</p>
          <label>
            {t("employeeChats.taskName")}
            <input
              required
              autoFocus
              maxLength={200}
              value={title}
              onChange={(event) => setTitle(event.currentTarget.value)}
            />
          </label>
          {error && (
            <p className="project-entry-status" role="alert">
              {error}
            </p>
          )}
          <div className="project-entry-buttons">
            <Button
              unstyled
              type="button"
              className="button"
              disabled={creating}
              onClick={() => dialog.current?.close()}
            >
              {t("common.cancel")}
            </Button>
            <Button unstyled type="submit" className="button primary" disabled={!title.trim() || creating}>
              {t(creating ? "employeeChats.creatingTask" : "employeeChats.createTask")}
            </Button>
          </div>
        </form>
      </dialog>
    </>
  );
}
