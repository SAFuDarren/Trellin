import { Button } from "../ui/Button";
import { useEffect, useMemo, useRef, useState, type ReactNode, type Ref } from "react";
import { useTranslation } from "react-i18next";
import type { AgentWorkSummary } from "../api/agentWork";
import { ApiError } from "../api/client";
import {
  conversationErrorText,
  conversationRecipientLabel,
  defaultAgentId,
  recentAgentConversation,
  useConversationActions,
  useConversations,
  type ConversationSummary,
} from "../api/conversations";
import { useThreads, type Thread } from "../api/sections";
import { useTeamAgents, type TeamAgent } from "../api/teamAgents";
import { ConversationPanel } from "../components/ConversationPanel";
import { DIRECT_MODEL } from "../components/ConversationRecipients";
import { EmployeeChatHeader, EmployeeStatus, type EmployeeAssignmentState } from "../components/EmployeeChatHeader";
import { FeedEntry } from "../components/FeedEntry";
import { Menu } from "../components/FloatingControls";
import { Chevron, Clock } from "../components/Icons";
import { NewConversation } from "../components/NewConversation";
import { Empty, PageHead, SectionFrame, SectionPanel } from "../components/SectionLayout";
import { AgentTemplateList, agentDraft } from "../components/AgentTemplates";
import { TeamAgentAvatar } from "../components/TeamAgentAvatar";
import { TeamAgentWizard } from "../components/TeamAgentProfiles";
import { PersonalCoordinatorView } from "../components/PersonalCoordinatorView";
import { WorkingPreferencesView } from "../components/WorkingPreferencesView";
import { useStickyValue } from "../hooks/useStickyValue";
import { EMPLOYEE_CHAT_PATH } from "../shell/route";
import { destinationHref, openInDestinationLabel } from "../shell/spaces";
import { proofActivityKey } from "../shell/workspaceActivity";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { nodeTitle, timeText } from "../workbench/text";
import "../styles/chats-page.css";

const HISTORY_ROUTE = "history";
const NEW_ROUTE = "new";
const DIRECT_ROUTE = "new/model";
const PREFERENCES_ROUTE = "preferences";
const COORDINATOR_ROUTE = "coordinator";

function proofKey(thread: Thread) {
  return proofActivityKey(thread.claim_id, thread.node_id);
}

export function ConversationsPage({
  session,
  sub,
  onOpen,
  runningByProofNode,
  agentWork,
}: {
  session: string;
  sub: string;
  onOpen: (claimId: string, nodeId?: string) => void;
  runningByProofNode: ReadonlyMap<string, number>;
  agentWork?: { tasks: AgentWorkSummary[]; pending: boolean; unavailable: boolean };
}) {
  const { t, i18n } = useTranslation();
  const proof = useThreads(session);
  const direct = useConversations(session);
  const profiles = useTeamAgents(session);
  const actions = useConversationActions(session);
  const [creating, setCreating] = useState(false);
  const [createError, setCreateError] = useState<{ route: string; message: string; named: boolean }>();
  const [employeeQuery, setEmployeeQuery] = useState("");
  const [templateDraft, setTemplateDraft] = useState<TeamAgent | null>(null);
  const lastTask = useRef(new Map<string, string>());
  const taskSwitcher = useRef<HTMLButtonElement>(null);
  const refocusTaskSwitcher = useRef(false);
  const createRequests = useRef(new Map<string, { title: string; requestId: string }>());
  const conversations = direct.data?.threads ?? [];
  const employees = [...(profiles.data?.agents ?? [])].sort((a, b) => a.name.localeCompare(b.name, i18n.language));
  const tasksByEmployee = new Map<string, ConversationSummary[]>(employees.map(({ id }) => [id, []]));
  const history: ConversationSummary[] = [];
  for (const thread of conversations) {
    const employeeTasks = thread.agent_id ? tasksByEmployee.get(thread.agent_id) : undefined;
    (employeeTasks ?? history).push(thread);
  }
  const employeeId = sub.startsWith(EMPLOYEE_CHAT_PATH) ? sub.slice(EMPLOYEE_CHAT_PATH.length) : undefined;
  const historyView = sub === HISTORY_ROUTE;
  const preferencesView = sub === PREFERENCES_ROUTE;
  const coordinatorView = sub === COORDINATOR_ROUTE;
  const newView = sub === NEW_ROUTE || sub === DIRECT_ROUTE;
  const showProof = sub.includes("|");
  const selected = sub ? conversations.find((item) => item.id === sub) : undefined;
  const employee = employees.find((item) => item.id === (selected?.agent_id ?? employeeId));
  const tasks = employee ? (tasksByEmployee.get(employee.id) ?? []) : [];
  const current = selected ?? (!sub && !profiles.isPending && employees.length === 0 ? conversations[0] : undefined);
  const currentId = current?.id;
  const currentEmployeeId = employee?.id;
  const currentHash = window.location.hash;
  const backToHistory = employees.length > 0 && (showProof || Boolean(selected && !employee));
  const proofRows = proof.data?.threads ?? [];
  const selectedProof = showProof ? proofRows.find((thread) => proofKey(thread) === sub) : undefined;
  const backLabel = t(backToHistory ? "employeeChats.history" : "conversations.backToList");
  const back = (
    <a
      href={destinationHref("chat", backToHistory ? HISTORY_ROUTE : "")}
      className={employee ? "chat-back icon-button" : "chat-back"}
      title={backLabel}
    >
      <Chevron />
      <span className={employee ? "sr-only" : undefined}>{backLabel}</span>
    </a>
  );

  // #328: a new conversation keeps the Agent it started with while it is being created.
  const defaultRecipient = useStickyValue(defaultAgentId(conversations, employees, i18n.language), sub);
  // #328: with saved Agents, Chats opens on the latest Agent conversation, or the first Agent's chat.
  const landing =
    !sub && profiles.isSuccess && !direct.isPending && employees.length > 0
      ? destinationHref(
          "chat",
          recentAgentConversation(
            conversations,
            employees.map(({ id }) => id),
          )?.id ?? EMPLOYEE_CHAT_PATH + employees[0]!.id,
        )
      : undefined;
  // Only arriving at Chats lands on an Agent; going back to the list from inside Chats stays on the list.
  const landed = useRef(false);
  useEffect(() => {
    if (sub) landed.current = true;
  }, [sub]);
  useEffect(() => {
    if (!landing || landed.current) return;
    landed.current = true;
    window.location.replace(landing);
  }, [landing]);

  useEffect(() => {
    if (currentEmployeeId && currentId) lastTask.current.set(currentEmployeeId, currentId);
    if (refocusTaskSwitcher.current) {
      taskSwitcher.current?.focus();
      refocusTaskSwitcher.current = false;
    }
  }, [currentEmployeeId, currentId]);

  function openEmployee(profile: TeamAgent) {
    if (profile.id === currentEmployeeId && currentId) return destinationHref("chat", currentId);
    const previous = lastTask.current.get(profile.id);
    const matches = tasksByEmployee.get(profile.id) ?? [];
    const thread = matches.find((item) => item.id === previous) ?? matches[0];
    return destinationHref("chat", thread?.id ?? EMPLOYEE_CHAT_PATH + profile.id);
  }

  async function create(agent?: TeamAgent, title = t("conversations.defaultTitle")) {
    const from = window.location.hash;
    const key = `${session}/${agent ? agent.id : "direct"}`;
    const pending = createRequests.current.get(key);
    const requestId = pending?.title === title ? pending.requestId : crypto.randomUUID();
    createRequests.current.set(key, { title, requestId });
    setCreating(true);
    setCreateError(undefined);
    try {
      const thread = await actions.create(title, {}, agent?.id, requestId);
      createRequests.current.delete(key);
      if (window.location.hash === from) window.location.hash = destinationHref("chat", thread.id);
      return true;
    } catch (error) {
      const stale = error instanceof ApiError && (error.code ?? error.message) === "conversation.stale";
      if (stale) createRequests.current.delete(key);
      setCreateError({
        route: sub,
        message: stale && agent ? t("employeeChats.retryCreate") : conversationErrorText(t, error),
        named: Boolean(agent),
      });
      return false;
    } finally {
      setCreating(false);
    }
  }

  function row(thread: ConversationSummary) {
    const turn = thread.latest_turn;
    const model = turn ? conversationRecipientLabel(t, turn.provider, turn.model ?? turn.requested_model) : "";
    const status =
      thread.running || thread.activity_state === "running"
        ? t("conversations.working")
        : thread.activity_state === "queued"
          ? t("employeeChats.taskQueued")
          : thread.activity_state === "blocked"
            ? t("employeeChats.taskBlocked")
            : turn?.status === "failed" || thread.activity_state === "failed"
              ? t("conversations.lastSendFailed")
              : turn?.status === "answered"
                ? t("conversations.replied")
                : "";
    const at = turn?.at ?? thread.updated_at;
    return (
      <li key={thread.id}>
        <a
          className="chat-list-item"
          href={destinationHref("chat", thread.id)}
          aria-current={current?.id === thread.id ? "page" : undefined}
        >
          <span className="chat-list-item-heading">
            <strong title={thread.title}>{thread.title}</strong>
            <time dateTime={at}>{timeText(i18n.language, at, true)}</time>
          </span>
          {(model || status) && (
            <span className="chat-list-info">
              {model && (
                <span className="chat-list-model" title={model}>
                  {model}
                </span>
              )}
              {status && (
                <span className="chat-list-status" data-state={turn?.status}>
                  {status}
                </span>
              )}
            </span>
          )}
          <span className="chat-list-preview" title={turn?.preview}>
            {turn?.preview || t("conversations.emptyThread")}
          </span>
        </a>
      </li>
    );
  }

  const newConversation = (
    <Button
      unstyled
      type="button"
      className="icon-button"
      disabled={creating}
      aria-label={t("conversations.new")}
      title={t("conversations.new")}
      onClick={() => {
        window.location.hash = destinationHref("chat", NEW_ROUTE);
      }}
    >
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M3.5 8h9 M8 3.5v9" />
      </svg>
    </Button>
  );
  const narrowDetail = Boolean(sub);
  const search = employeeQuery.trim().toLocaleLowerCase(i18n.language);
  const visibleEmployees = employees.filter((agent) => agent.name.toLocaleLowerCase(i18n.language).includes(search));
  const error = createError?.route === sub ? createError : undefined;
  // With no saved Agents the panel leads with the templates, so an empty direct history needs no note.
  const quietEmpty = profiles.isSuccess && employees.length === 0;
  const mainPending =
    !historyView &&
    !preferencesView &&
    !coordinatorView &&
    !(showProof && selectedProof) &&
    !(!showProof && current) &&
    !employee &&
    Boolean(sub) &&
    !newView &&
    (direct.isPending || (showProof && proof.isPending) || ((!sub || Boolean(employeeId)) && profiles.isPending));
  const historyList = (
    <History
      rows={history}
      quietEmpty={quietEmpty}
      pending={direct.isPending || profiles.isPending}
      announce={!mainPending}
      error={direct.isError ? conversationErrorText(t, direct.error) : undefined}
      retrying={direct.isFetching}
      onRetry={() => void direct.refetch()}
      renderRow={row}
      proofRows={proofRows}
      selectedProof={selectedProof}
      runningByProofNode={runningByProofNode}
    />
  );

  function compose(initialRecipient?: string, focus = newView) {
    const recipient = initialRecipient ?? defaultRecipient;
    return (
      <NewConversation
        // Each Agent's composer is its own, so switching Agents focuses the new one.
        key={recipient ?? ""}
        session={session}
        agents={employees}
        agentsPending={profiles.isPending}
        agentsError={profiles.isError}
        initialRecipient={recipient}
        focusComposer={focus}
        onCreated={(thread) => {
          if (window.location.hash === currentHash) window.location.hash = destinationHref("chat", thread.id);
        }}
      />
    );
  }

  function conversationActions(
    thread: ConversationSummary,
    remove: () => void,
    removeDisabled: boolean,
    triggerRef: Ref<HTMLButtonElement>,
  ) {
    const { claim_id: claimId, node_id: nodeId } = thread;
    return (
      <>
        {back}
        <Menu
          label={t("conversations.actions")}
          triggerRef={triggerRef}
          triggerClassName="icon-button chats-actions-trigger"
          className="chats-actions-menu"
          placement="bottom-end"
          trigger={
            <svg viewBox="0 0 18 18" aria-hidden="true">
              <path d="M4 9h.1 M9 9h.1 M14 9h.1" />
            </svg>
          }
          groups={[
            {
              options: claimId
                ? [
                    {
                      id: "open-workbench",
                      label: openInDestinationLabel(t, "map"),
                      onSelect: () => onOpen(claimId, nodeId ?? undefined),
                    },
                  ]
                : [],
            },
            {
              options: [
                {
                  id: "open-coordinator",
                  label: t("coordinator.menuLabel"),
                  onSelect: () => {
                    window.location.hash = destinationHref("chat", COORDINATOR_ROUTE);
                  },
                },
                {
                  id: "open-working-preferences",
                  label: t("workingPreferences.manage"),
                  onSelect: () => {
                    window.location.hash = destinationHref("chat", PREFERENCES_ROUTE);
                  },
                },
              ],
            },
            {
              options: [
                {
                  id: "remove-conversation",
                  label: t("conversations.remove"),
                  destructive: true,
                  disabled: removeDisabled,
                  onSelect: remove,
                },
              ],
            },
          ]}
        />
      </>
    );
  }

  const activeAssignmentsByEmployee = useMemo(() => {
    const grouped = new Map<string, number>();
    for (const item of agentWork?.tasks ?? []) {
      if (!item.agent_id) continue;
      if (item.status !== "running" && item.status !== "queued") continue;
      grouped.set(item.agent_id, (grouped.get(item.agent_id) ?? 0) + 1);
    }
    return grouped;
  }, [agentWork?.tasks]);

  function assignmentState(agentId: string): EmployeeAssignmentState | undefined {
    if (!agentWork) return undefined;
    return {
      active: activeAssignmentsByEmployee.get(agentId) ?? 0,
      pending: agentWork.pending,
      unavailable: agentWork.unavailable,
    };
  }

  function employeeHeader(profile: TeamAgent, extra: ReactNode) {
    return (
      <EmployeeChatHeader
        employee={profile}
        tasks={tasks}
        assignments={assignmentState(profile.id)}
        current={current}
        actions={extra}
        creating={creating}
        listPending={direct.isPending}
        listError={direct.isError}
        error={error?.named ? error.message : undefined}
        onShowCreate={() => setCreateError(undefined)}
        onCreate={(title) => create(profile, title)}
        switcherRef={taskSwitcher}
        onSwitch={(threadId) => {
          refocusTaskSwitcher.current = true;
          window.location.hash = destinationHref("chat", threadId);
        }}
      />
    );
  }

  const panel = (
    <SectionPanel
      title={t("rail.chat")}
      actions={
        employees.length > 0 ? (
          <a
            className="icon-button employee-chat-history-link"
            href={destinationHref("chat", HISTORY_ROUTE)}
            aria-current={historyView ? "page" : undefined}
            aria-label={t("employeeChats.history")}
            title={t("employeeChats.history")}
          >
            <Clock />
          </a>
        ) : (
          !profiles.isPending && newConversation
        )
      }
    >
      <div className="chat-list-scroll">
        {error && !error.named && (
          <p className="chat-list-note" role="alert">
            {error.message}
          </p>
        )}
        {employees.length ? (
          <>
            <label className="search-field employee-chat-search">
              <input
                type="search"
                value={employeeQuery}
                placeholder={t("employeeChats.search")}
                aria-label={t("employeeChats.search")}
                onChange={(event) => setEmployeeQuery(event.currentTarget.value)}
              />
            </label>
            {visibleEmployees.length ? (
              <ul aria-label={t("employeeChats.employees")}>
                {visibleEmployees.map((profile) => (
                  <li key={profile.id}>
                    <a
                      className="nav-item chat-list-item employee-chat-person"
                      href={openEmployee(profile)}
                      aria-current={profile.id === employee?.id ? "page" : undefined}
                    >
                      <TeamAgentAvatar avatar={profile.avatar} name={profile.name} />
                      <span className="employee-chat-person-label">
                        <strong title={profile.name}>{profile.name}</strong>
                        {profile.description && (
                          <span className="employee-chat-person-role" title={profile.description}>
                            {profile.description}
                          </span>
                        )}
                        {!direct.isPending && (
                          <EmployeeStatus
                            tasks={tasksByEmployee.get(profile.id) ?? []}
                            assignments={assignmentState(profile.id)}
                            chatsUnavailable={direct.isError}
                          />
                        )}
                      </span>
                    </a>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="chat-list-note">{t("employeeChats.noMatches")}</p>
            )}
          </>
        ) : (
          <>
            {profiles.isSuccess && (
              // #323: with no saved Agents, Chats offers the role templates instead of an empty list.
              <section className="chat-agent-templates" aria-labelledby="chat-agent-templates-title">
                <h3 id="chat-agent-templates-title">{t("agentTemplates.chatsTitle")}</h3>
                <p>{t("agentTemplates.chatsIntro")}</p>
                <AgentTemplateList compact onChoose={(template) => setTemplateDraft(agentDraft(t, template))} />
              </section>
            )}
            {historyList}
          </>
        )}
      </div>
      {templateDraft && (
        <TeamAgentWizard
          session={session}
          initial={templateDraft}
          initialStep="details"
          onClose={() => setTemplateDraft(null)}
          onSaved={(agent) => {
            window.location.hash = destinationHref("chat", EMPLOYEE_CHAT_PATH + agent.id);
          }}
        />
      )}
    </SectionPanel>
  );
  return (
    <SectionFrame panel={panel} chatThread={narrowDetail}>
      {preferencesView ? (
        <>
          <PageHead title={t("workingPreferences.title")} note={t("workingPreferences.subtitle")} actions={back} />
          <WorkingPreferencesView session={session} />
        </>
      ) : coordinatorView ? (
        <>
          <PageHead title={t("coordinator.title")} note={t("coordinator.subtitle")} actions={back} />
          <div className="page-body">
            <PersonalCoordinatorView session={session} />
          </div>
        </>
      ) : historyView ? (
        <>
          <PageHead title={t("employeeChats.history")} actions={back} />
          <div className="chat-history-content">{historyList}</div>
        </>
      ) : showProof && selectedProof ? (
        <ProofHistory key={proofKey(selectedProof)} thread={selectedProof} onOpen={onOpen} back={back} />
      ) : !showProof && current ? (
        <ConversationPanel
          key={session + "/" + current.id}
          session={session}
          thread={current}
          employee={employee}
          recipientChoice={{
            agents: employees,
            pending: profiles.isPending,
            onSelect: (id) => {
              if (id === (current.agent_id ?? DIRECT_MODEL)) return;
              const recipient = employees.find((profile) => profile.id === id);
              if (recipient) window.location.hash = openEmployee(recipient);
              else if (id === DIRECT_MODEL) window.location.hash = destinationHref("chat", DIRECT_ROUTE);
            },
          }}
          onRemove={() => {
            window.location.hash = employee
              ? destinationHref(
                  "chat",
                  tasks.find((task) => task.id !== current.id)?.id ?? EMPLOYEE_CHAT_PATH + employee.id,
                )
              : destinationHref("chat", employees.length ? HISTORY_ROUTE : "");
          }}
          header={({ remove, removeDisabled, triggerRef }) =>
            employee ? (
              employeeHeader(employee, conversationActions(current, remove, removeDisabled, triggerRef))
            ) : (
              <PageHead
                title={current.title}
                note={t(
                  current.node_id
                    ? "conversations.nodeScope"
                    : current.claim_id
                      ? "conversations.claimScope"
                      : "conversations.projectScope",
                )}
                actions={conversationActions(current, remove, removeDisabled, triggerRef)}
              />
            )
          }
        />
      ) : employee ? (
        <>
          {employeeHeader(employee, back)}
          {direct.isError && (
            <LoadError
              message={conversationErrorText(t, direct.error)}
              onRetry={() => void direct.refetch()}
              retrying={direct.isFetching}
            />
          )}
          {/* #323: opening an Agent from the panel is ready to type to it. */}
          {compose(employee.id, true)}
        </>
      ) : !sub || newView ? (
        <>
          <PageHead
            title={t(newView ? "agentDock.newConversation" : "rail.chat")}
            actions={newView ? back : undefined}
          />
          {direct.isError && (
            <LoadError
              message={conversationErrorText(t, direct.error)}
              onRetry={() => void direct.refetch()}
              retrying={direct.isFetching}
            />
          )}
          {compose(sub === DIRECT_ROUTE ? DIRECT_MODEL : undefined)}
        </>
      ) : (
        <>
          <PageHead title={t("rail.chat")} actions={back} />
          {direct.isError && !showProof ? (
            <LoadError
              fill
              message={conversationErrorText(t, direct.error)}
              onRetry={() => void direct.refetch()}
              retrying={direct.isFetching}
            />
          ) : proof.isError && showProof ? (
            <LoadError
              fill
              message={conversationErrorText(t, proof.error)}
              onRetry={() => void proof.refetch()}
              retrying={proof.isFetching}
            />
          ) : mainPending ? (
            <div className="conversation-panel">
              <LoadingRegion
                as="ol"
                className="chat-feed chat-feed-loading"
                ariaLabel={t("chat.feed")}
                label={t("common.loading")}
              >
                <li className="chat-feed-placeholder-item" data-from="you" aria-hidden="true">
                  <PlaceholderBar width="42px" />
                  <div className="chat-feed-placeholder-bubble">
                    <PlaceholderBar width="86%" />
                    <PlaceholderBar width="60%" />
                  </div>
                </li>
                <li className="chat-feed-placeholder-item" data-from="model" aria-hidden="true">
                  <PlaceholderBar width="96px" />
                  <div className="chat-feed-placeholder-bubble">
                    <PlaceholderBar width="92%" />
                    <PlaceholderBar width="74%" />
                  </div>
                </li>
              </LoadingRegion>
            </div>
          ) : employeeId && profiles.isError ? (
            <LoadError
              fill
              message={t("teamAgents.listFailed")}
              onRetry={() => void profiles.refetch()}
              retrying={profiles.isFetching}
            />
          ) : (
            <Empty>
              {sub
                ? t("conversations.conversationMissing")
                : t(employees.length ? "employeeChats.chooseEmployee" : "conversations.emptyProject")}
            </Empty>
          )}
        </>
      )}
    </SectionFrame>
  );
}

function History({
  rows,
  pending,
  announce = true,
  error,
  retrying = false,
  onRetry,
  renderRow,
  proofRows,
  selectedProof,
  runningByProofNode,
  quietEmpty = false,
}: {
  quietEmpty?: boolean;
  rows: ConversationSummary[];
  pending: boolean;
  announce?: boolean;
  error?: string;
  retrying?: boolean;
  onRetry?: () => void;
  renderRow: (thread: ConversationSummary) => ReactNode;
  proofRows: Thread[];
  selectedProof?: Thread;
  runningByProofNode: ReadonlyMap<string, number>;
}) {
  const { t, i18n } = useTranslation();
  return (
    <>
      {pending ? (
        <LoadingRegion className="chat-list-loading" label={t("common.loading")} announce={announce}>
          {[0, 1, 2].map((index) => (
            <div className="chat-list-placeholder-row" key={index} aria-hidden="true">
              <PlaceholderBar width={index % 2 ? "68%" : "82%"} />
              <PlaceholderBar width="54%" />
            </div>
          ))}
        </LoadingRegion>
      ) : error ? (
        <LoadError message={error} onRetry={onRetry} retrying={retrying} />
      ) : rows.length ? (
        <ul aria-label={t("conversations.threads")}>{rows.map(renderRow)}</ul>
      ) : (
        !quietEmpty && <p className="chat-list-note">{t("conversations.noConversations")}</p>
      )}
      {proofRows.length > 0 && (
        <section className="chat-proof-list" aria-label={t("conversations.proofActivity")}>
          <h2>{t("conversations.proofActivity")}</h2>
          <ul>
            {proofRows.map((thread) => {
              const running = runningByProofNode.get(proofKey(thread)) ?? 0;
              return (
                <li key={proofKey(thread)}>
                  <a
                    className="chat-list-item"
                    href={destinationHref("chat", proofKey(thread))}
                    aria-current={thread === selectedProof ? "page" : undefined}
                  >
                    <span className="chat-list-item-heading">
                      <strong>{nodeTitle(t, thread.node)}</strong>
                      {thread.last_at && (
                        <time dateTime={thread.last_at}>{timeText(i18n.language, thread.last_at, true)}</time>
                      )}
                    </span>
                    {thread.claim_title && <span className="chat-list-preview">{thread.claim_title}</span>}
                    {running > 0 && (
                      <span className="chat-list-status" data-state="running">
                        {t("threads.running", { count: running })}
                      </span>
                    )}
                  </a>
                </li>
              );
            })}
          </ul>
        </section>
      )}
    </>
  );
}

function ProofHistory({
  thread,
  onOpen,
  back,
}: {
  thread: Thread;
  onOpen: (claimId: string, nodeId?: string) => void;
  back: ReactNode;
}) {
  const { t } = useTranslation();
  const [model, setModel] = useState("all");
  const events = thread.events.filter(
    (event) => model === "all" || (model === "you" ? event.kind === "guidance" : event.model === model),
  );
  return (
    <div className="chats-proof-history">
      <PageHead
        title={nodeTitle(t, thread.node)}
        note={thread.claim_title ?? t("conversations.proofActivity")}
        actions={
          <>
            {back}
            <Button
              unstyled
              type="button"
              className="conversation-text-action"
              onClick={() => onOpen(thread.claim_id, thread.node_id)}
            >
              {openInDestinationLabel(t, "map")}
            </Button>
          </>
        }
      />
      <div className="thread-filters" role="group" aria-label={t("threads.filter")}>
        {["all", ...thread.models, "you"].map((value) => (
          <Button
            unstyled
            key={value}
            type="button"
            className="chip"
            aria-pressed={model === value}
            onClick={() => setModel(value)}
          >
            {value === "all" ? t("threads.allModels") : value === "you" ? t("threads.yourNotes") : value}
          </Button>
        ))}
      </div>
      <ol className="chat-feed thread-feed" tabIndex={0} aria-label={t("chat.feed")}>
        {events.length ? (
          events.map((event) => <FeedEntry key={event.id} record={event} />)
        ) : (
          <li className="chat-empty">{t("threads.empty")}</li>
        )}
      </ol>
    </div>
  );
}
