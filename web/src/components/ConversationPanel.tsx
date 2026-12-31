import { Button } from "../ui/Button";
import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent, type ReactNode, type Ref } from "react";
import { useTranslation } from "react-i18next";
import {
  conversationErrorText,
  conversationRecipientLabel,
  useConversation,
  useConversationActions,
  type ConversationActivityStage,
  type ConversationChildActivity,
  type ConversationMessage,
  type ConversationPreview,
  type ConversationRequest,
  type ConversationRuntimeEvent,
  type ConversationSummary,
} from "../api/conversations";
import { useTeamAgents, type TeamAgent } from "../api/teamAgents";
import { useWorkingPreferences } from "../api/workingPreferences";
import { useComposerKeyboard } from "../hooks/useComposerKeyboard";
import { useConversationEditor } from "../shell/ConversationEditors";
import { destinationHref } from "../shell/spaces";
import { Badge } from "../ui/Badge";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { timeText } from "../workbench/text";
import { SendArrow, Spin } from "./Icons";
import { Menu } from "./FloatingControls";
import { TeamAgentAvatar } from "./TeamAgentAvatar";
import { TechnicalDetails } from "./TechnicalDetails";
import { ModelConnections } from "./ModelConnections";
import { ConversationModelPicker, useConversationModels, previewMatchesModel } from "./ConversationModels";
import {
  ConversationRecipient,
  ConversationStarters,
  DIRECT_MODEL,
  type RecipientChoice,
} from "./ConversationRecipients";
import "../styles/conversation-composer.css";
import "../styles/working-preferences.css";

export function ConversationPanel({
  session,
  thread,
  onRemove,
  header,
  employee,
  recipientChoice,
  focusComposer = false,
}: {
  session: string;
  thread: ConversationSummary;
  onRemove: () => void;
  header?: (actions: { remove: () => void; removeDisabled: boolean; triggerRef: Ref<HTMLButtonElement> }) => ReactNode;
  employee?: Pick<TeamAgent, "id" | "name" | "avatar" | "connection_id" | "revision">;
  recipientChoice?: RecipientChoice;
  focusComposer?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const detail = useConversation(session, thread.id);
  // Never infer a speaker from a selected model or a different open conversation.
  const employeeId = detail.data ? detail.data.thread.agent_id : thread.agent_id;
  const profiles = useTeamAgents(session, Boolean(employeeId && employee?.id !== employeeId && !recipientChoice));
  const agent =
    employee?.id === employeeId
      ? employee
      : (recipientChoice?.agents ?? profiles.data?.agents)?.find((profile) => profile.id === employeeId);
  const missingProfile =
    (recipientChoice?.pending ?? profiles.isPending) ? t("common.loading") : t("conversations.unavailableAgent");
  const employeeScoped = Boolean(employeeId);
  const actions = useConversationActions(session);
  const models = useConversationModels(session, { discoverLocal: !employeeScoped });
  const { editor, update, reserve, release, keepsRequest } = useConversationEditor(session, thread.id);
  const { text, selectedModel, pending, error, omitHistory } = editor;
  const [removing, setRemoving] = useState(false);
  const [showDetails, setShowDetails] = useState(Boolean(editor.preview));
  const [managingModels, setManagingModels] = useState(false);
  const [excludedPrefIds, setExcludedPrefIds] = useState<string[]>([]);
  const preferencesQuery = useWorkingPreferences(session, showDetails);
  const activePreferences = (preferencesQuery.data?.preferences ?? []).filter((pref) => pref.enabled);
  const selectedPrefIds =
    excludedPrefIds.length > 0
      ? activePreferences.filter((pref) => !excludedPrefIds.includes(pref.id)).map((pref) => pref.id)
      : undefined;
  const modelTrigger = useRef<HTMLButtonElement>(null);
  const archiveTrigger = useRef<HTMLButtonElement>(null);
  const restoreArchiveFocus = useRef(false);
  const prepared = editor.preview;
  const currentScope = useRef<string | null>(null);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const recipientTrigger = useRef<HTMLButtonElement>(null);
  const composerKeyboard = useComposerKeyboard(() => {
    if (!recipientTrigger.current || recipientTrigger.current.disabled) return false;
    recipientTrigger.current.click();
    return true;
  });
  const initialFocus = useRef(focusComposer);
  const formId = useId();
  const feed = useRef<HTMLOListElement>(null);
  const nearEnd = useRef(true);
  const messages = detail.data?.thread.messages ?? [];
  const running = detail.data?.thread.running ?? thread.running;
  const sending = pending === "send";
  const empty = detail.isSuccess && messages.length === 0 && !sending && !running;
  const latestError = detail.data?.thread.latest_error;
  const latestMessage = messages[messages.length - 1];
  const connection = models.options.find(
    (option) => option.id === (employeeScoped ? agent?.connection_id : selectedModel),
  );
  const startedAt = running
    ? latestMessage?.role === "user"
      ? latestMessage.at
      : (detail.data?.thread.updated_at ?? thread.updated_at)
    : undefined;
  const liveEvents: ConversationRuntimeEvent[] = detail.data?.thread.live_events ?? thread.live_events ?? [];
  const childActivities: ConversationChildActivity[] =
    detail.data?.thread.child_activities ?? thread.child_activities ?? [];
  const latestLiveEvent = liveEvents[liveEvents.length - 1];
  const messageLabel = agent ? t("employeeChats.messageEmployee", { name: agent.name }) : t("conversations.message");
  const waiting = agent ? t("conversations.awaitingEmployee", { name: agent.name }) : t("conversations.awaitingReply");
  const liveStatusText = sending
    ? t("conversations.sending")
    : latestLiveEvent
      ? latestLiveEvent.message
        ? `${t(`conversations.liveStages.${latestLiveEvent.stage}`, { defaultValue: waiting })} · ${latestLiveEvent.message}`
        : t(`conversations.liveStages.${latestLiveEvent.stage}`, { defaultValue: waiting })
      : waiting;
  const disabled = Boolean(pending || running || removing);
  const canPrepare = Boolean(!disabled && !detail.isError && detail.data && connection && text.trim());
  const scope = JSON.stringify([
    thread.id,
    detail.data?.thread.revision,
    employeeId,
    agent?.revision,
    connection?.id,
    connection?.fingerprint,
    omitHistory ? "without-history" : "with-history",
    ...(selectedPrefIds !== undefined ? [selectedPrefIds] : []),
  ]);
  const details = prepared?.scope === scope ? prepared.payload : null;
  const hasEarlierMessages = (detail.data?.thread.revision ?? thread.revision) > 0 || messages.length > 0;
  const nodeContext = thread.node_id && t("conversations.includesNode");
  const context = [
    nodeContext,
    hasEarlierMessages && t(omitHistory ? "conversations.withoutEarlier" : "conversations.includesRecent"),
  ].filter(Boolean);
  const taskScope = employeeScoped && t("employeeChats.taskScope", { title: thread.title });
  const destination = connection && t(connection.local ? "conversations.onDevice" : "conversations.external");

  useLayoutEffect(() => {
    currentScope.current = scope;
    return () => {
      currentScope.current = null;
    };
  }, [scope]);

  useLayoutEffect(() => {
    if (feed.current && nearEnd.current) feed.current.scrollTop = feed.current.scrollHeight;
  }, [latestMessage?.id, running, sending]);

  useLayoutEffect(() => {
    if (removing || !restoreArchiveFocus.current) return;
    restoreArchiveFocus.current = false;
    archiveTrigger.current?.focus({ preventScroll: true });
  }, [removing]);

  useEffect(() => {
    if (initialFocus.current && detail.data && !disabled) {
      initialFocus.current = false;
      textarea.current?.focus();
    }
  }, [detail.data, disabled]);

  function errorText(code: string) {
    return t(`errors.${code}`, { defaultValue: t("conversations.failed") });
  }

  function changeDraft(change: { text?: string; selectedModel?: string; omitHistory?: boolean }) {
    update((state) => ({ ...state, ...change, request: null, preview: undefined, error: "" }));
  }

  function setPrepared(preview?: ConversationPreview) {
    update((state) => ({ ...state, preview: preview ? { scope, payload: preview } : undefined }));
  }

  async function prepare(send: boolean) {
    if (!canPrepare || !connection) return;
    if (send && prepared && !details) {
      setPrepared();
      update((state) => ({ ...state, error: t("errors.conversation.stale") }));
      return;
    }
    if (!reserve()) return;
    const textToSend = text.trim();
    const previous = editor.request;
    const body: ConversationRequest =
      previous?.text === textToSend &&
      previous.connection_id === connection.id &&
      (previous.include_history !== false) === !omitHistory &&
      JSON.stringify(previous.preference_ids ?? null) === JSON.stringify(selectedPrefIds ?? null)
        ? previous
        : {
            thread_id: thread.id,
            connection_id: connection.id,
            text: textToSend,
            request_id: crypto.randomUUID(),
            ...(omitHistory ? { include_history: false } : {}),
            ...(selectedPrefIds !== undefined
              ? selectedPrefIds.length > 0
                ? { preference_ids: selectedPrefIds }
                : { use_preferences: false }
              : {}),
          };
    if (send) nearEnd.current = true;
    update((state) => ({ ...state, request: body, error: "", pending: send ? "send" : "preview" }));
    try {
      const preview = details ?? (await actions.preview(body));
      // Once Send was requested, switching panels can retire this editor while the workspace still owns the request.
      // The server checks the signed recipient, thread revision and outgoing context again before recording the turn.
      if (currentScope.current === null && !(send && keepsRequest())) return;
      if (
        (currentScope.current !== null && currentScope.current !== scope) ||
        !previewMatchesModel(preview, connection)
      ) {
        setPrepared();
        update((state) => ({ ...state, error: t("errors.conversation.stale") }));
        return;
      }
      if (send) {
        await actions.send(body, preview.token, preview.external);
        update((state) => ({ ...state, text: state.text.trim() === textToSend ? "" : state.text, request: null }));
        setPrepared();
        setShowDetails(false);
      } else {
        setPrepared(preview);
      }
    } catch (cause) {
      setPrepared();
      update((state) => ({ ...state, error: conversationErrorText(t, cause) }));
    } finally {
      release();
      update((state) => ({ ...state, pending: null }));
    }
  }

  function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    void prepare(true);
  }

  async function archive() {
    if (running || !reserve()) return;
    update((state) => ({ ...state, pending: "archive", error: "" }));
    try {
      await actions.archive(thread.id);
      update((state) => ({ ...state, text: "", request: null }));
      if (currentScope.current !== null) onRemove();
    } catch (cause) {
      update((state) => ({ ...state, error: conversationErrorText(t, cause) }));
    } finally {
      release();
      setRemoving(false);
      update((state) => ({ ...state, pending: null }));
    }
  }

  const recipient = (provider: string, model: string) => conversationRecipientLabel(t, provider, model);

  function modelSpeaker(message: ConversationMessage): string {
    if (message.provider && message.model) return recipient(message.provider, message.model);
    if (message.provider && message.requested_model) {
      return t("conversations.requestedModel", { name: recipient(message.provider, message.requested_model) });
    }
    return t("model.fallback");
  }
  const avatar = agent && <TeamAgentAvatar avatar={agent.avatar} name={agent.name} />;
  const remove = (
    <Button
      unstyled
      ref={archiveTrigger}
      type="button"
      className="conversation-text-action"
      disabled={disabled}
      onClick={() => setRemoving(true)}
    >
      {t("conversations.remove")}
    </Button>
  );
  return (
    <section className="conversation-panel" data-empty={empty || undefined} aria-label={thread.title}>
      {header?.({ remove: () => setRemoving(true), removeDisabled: disabled, triggerRef: archiveTrigger })}
      {detail.isPending ? (
        <LoadingRegion
          as="ol"
          className="chat-feed chat-feed-loading"
          ariaLabel={t("chat.feed")}
          label={t("common.loading")}
        >
          <li className="chat-feed-placeholder-item" data-from="you" aria-hidden="true">
            <PlaceholderBar width="42px" />
            <div className="chat-feed-placeholder-bubble">
              <PlaceholderBar width="90%" />
              <PlaceholderBar width="64%" />
            </div>
          </li>
          <li className="chat-feed-placeholder-item" data-from="model" aria-hidden="true">
            <PlaceholderBar width="96px" />
            <div className="chat-feed-placeholder-bubble">
              <PlaceholderBar width="96%" />
              <PlaceholderBar width="84%" />
              <PlaceholderBar width="58%" />
            </div>
          </li>
          <li className="chat-feed-placeholder-item" data-from="you" aria-hidden="true">
            <PlaceholderBar width="42px" />
            <div className="chat-feed-placeholder-bubble">
              <PlaceholderBar width="78%" />
            </div>
          </li>
        </LoadingRegion>
      ) : detail.isError ? (
        <div className="chat-feed">
          <LoadError
            fill
            message={conversationErrorText(t, detail.error)}
            onRetry={() => void detail.refetch()}
            retrying={detail.isFetching}
          />
        </div>
      ) : (
        <ol
          className="chat-feed"
          ref={feed}
          aria-label={t("chat.feed")}
          tabIndex={0}
          onScroll={({ currentTarget }) => {
            nearEnd.current = currentTarget.scrollHeight - currentTarget.scrollTop - currentTarget.clientHeight < 72;
          }}
        >
          {empty && (
            <li className="conversation-empty">
              {!text && (
                <ConversationStarters
                  anchor={{ claim_id: thread.claim_id ?? undefined, node_id: thread.node_id ?? undefined }}
                  onSelect={(value) => {
                    changeDraft({ text: value });
                    textarea.current?.focus();
                  }}
                />
              )}
            </li>
          )}
          {messages.map((message) => {
            const fromUser = message.role === "user";
            const named = !fromUser && employeeScoped;
            const showModel = named && message.provider && (message.model || message.requested_model);
            return (
              <li
                key={message.id}
                data-from={fromUser ? "you" : "model"}
                className={named && agent ? "agent-reply" : undefined}
              >
                {named && avatar}
                <span className="speaker">
                  <b>
                    {fromUser
                      ? t("conversations.you")
                      : named
                        ? (agent?.name ?? missingProfile)
                        : modelSpeaker(message)}
                  </b>
                  {showModel && <span>{modelSpeaker(message)}</span>}
                  {message.at && <time dateTime={message.at}>{timeText(i18n.language, message.at)}</time>}
                </span>
                <p className={fromUser ? "bubble" : "message"}>{message.text}</p>
                {!fromUser && message.applied_preferences && message.applied_preferences.length > 0 && (
                  <TechnicalDetails
                    className="prefs-applied-box"
                    summary={t("workingPreferences.applied.summary", { count: message.applied_preferences.length })}
                  >
                    <ul className="prefs-applied-list">
                      {message.applied_preferences.map((pref) => (
                        <li key={pref.id} className="prefs-applied-item">
                          <Badge tone={pref.kind === "explicit" ? "accent" : "review"}>
                            {t(`workingPreferences.kinds.${pref.kind}`)}
                          </Badge>
                          <Badge tone="neutral">{t(`workingPreferences.scopes.${pref.scope}`)}</Badge>
                          <strong>{pref.title}</strong>
                          {pref.source_thread_id ? (
                            <a href={destinationHref("chat", pref.source_thread_id)}>
                              {pref.source_thread_title || t("workingPreferences.provenance.openConversation")}
                            </a>
                          ) : (
                            <a href={destinationHref("chat", "preferences")}>{t("workingPreferences.manage")}</a>
                          )}
                        </li>
                      ))}
                    </ul>
                  </TechnicalDetails>
                )}
              </li>
            );
          })}
          {(sending || running) && (
            <li className="chat-send-status">
              {avatar}
              {employeeScoped && <Spin />}
              <span role="status">{liveStatusText}</span>
              {startedAt && <ReplyElapsed start={startedAt} locale={i18n.language} />}
            </li>
          )}
        </ol>
      )}
      {!detail.isPending && !detail.isError && (childActivities.length > 0 || liveEvents.length > 0) && (
        <ConversationActivityDrawer
          childActivities={childActivities}
          liveEvents={liveEvents}
          locale={i18n.language}
          running={Boolean(sending || running)}
          startedAt={startedAt}
        />
      )}
      <form className="composer direct-composer" onSubmit={send}>
        <label className="sr-only" htmlFor={formId + "-text"}>
          {messageLabel}
        </label>
        <textarea
          {...composerKeyboard}
          ref={textarea}
          id={formId + "-text"}
          value={text}
          rows={2}
          maxLength={1500}
          disabled={disabled || !detail.data}
          placeholder={messageLabel}
          onChange={(event) => changeDraft({ text: event.target.value })}
        />
        <div className="composer-row">
          <Menu
            label={t("conversations.contextMenu")}
            trigger={<ContextIcon />}
            triggerClassName="composer-menu-trigger composer-context-trigger"
            placement="top-start"
            disabled={removing}
            intro={<p className="composer-context-summary">{context.join(" · ") || t("conversations.messageOnly")}</p>}
            groups={[
              {
                options: [
                  {
                    id: "request-details",
                    label: t(showDetails ? "conversations.hideRequestDetails" : "conversations.requestDetails"),
                    onSelect: () => {
                      setShowDetails(!showDetails);
                      if (!showDetails && !details) void prepare(false);
                    },
                  },
                  {
                    id: "working-preferences",
                    label: t("workingPreferences.manage"),
                    onSelect: () => {
                      window.location.hash = destinationHref("chat", "preferences");
                    },
                  },
                ],
              },
            ]}
          />
          {recipientChoice && (
            <ConversationRecipient
              choice={{
                ...recipientChoice,
                onSelect: (id) => {
                  recipientChoice.onSelect(id);
                  textarea.current?.focus();
                },
              }}
              selected={employeeId ?? DIRECT_MODEL}
              disabled={removing}
              triggerRef={recipientTrigger}
              textarea={textarea}
            />
          )}
          {employeeScoped ? (
            connection && (
              <span className="composer-fixed-recipient" title={connection.label}>
                {connection.label}
              </span>
            )
          ) : (
            <ConversationModelPicker
              models={models}
              value={selectedModel}
              disabled={disabled}
              textarea={textarea}
              triggerRef={modelTrigger}
              onSelect={(model) => {
                if (model !== editor.selectedModel) changeDraft({ selectedModel: model });
              }}
              onManage={() => setManagingModels(true)}
            />
          )}
          <Button
            unstyled
            type="submit"
            className="send"
            disabled={!canPrepare}
            aria-label={t(pending === "send" || running ? "conversations.working" : "conversations.send")}
            title={t("conversations.send")}
            aria-describedby={formId + "-scope"}
          >
            {pending === "send" || running ? <Spin /> : <SendArrow />}
          </Button>
        </div>
        {models.error && <p role="alert">{t("modelConnections.failed")}</p>}
        {employeeScoped &&
          !connection &&
          !models.pending &&
          (agent || !(recipientChoice?.pending ?? profiles.isPending)) && (
            <p className="composer-status" role="status">
              {agent ? t("conversations.employeeConnectionUnavailable") : missingProfile}
            </p>
          )}
        {!sending && (error || latestError) && (
          <p className="composer-status" data-error="true" role="alert">
            {error || errorText(latestError ?? "")}
          </p>
        )}
        {!disabled && !error && latestError && !text && latestMessage?.role === "user" && (
          <Button
            unstyled
            type="button"
            className="conversation-text-action chat-reuse-draft"
            onClick={() => {
              changeDraft({ text: latestMessage.text });
              textarea.current?.focus();
            }}
          >
            {t("conversations.reuseDraft")}
          </Button>
        )}
      </form>
      <div className="conversation-context">
        <p id={formId + "-scope"}>
          {[taskScope, destination, nodeContext, !hasEarlierMessages && !nodeContext && t("conversations.messageOnly")]
            .filter(Boolean)
            .join(" · ")}
        </p>
        {hasEarlierMessages && (
          <label className="conversation-history-toggle" title={t("conversations.withoutEarlierHint")}>
            <input
              type="checkbox"
              checked={Boolean(omitHistory)}
              disabled={disabled}
              aria-description={t("conversations.withoutEarlierHint")}
              onChange={(event) => changeDraft({ omitHistory: event.target.checked })}
            />
            {t("conversations.withoutEarlier")}
          </label>
        )}
        {!header && <div className="conversation-secondary">{remove}</div>}
      </div>
      <div className="conversation-request" id={formId + "-request"} hidden={!showDetails}>
        {activePreferences.length > 0 && (
          <div className="prefs-turn-selector">
            <div className="prefs-turn-head">
              <span>{t("workingPreferences.turnSelector.title")}</span>
              <a href={destinationHref("chat", "preferences")}>{t("workingPreferences.manage")}</a>
            </div>
            <div className="prefs-turn-items">
              {activePreferences.map((pref) => {
                const checked = !excludedPrefIds.includes(pref.id);
                return (
                  <label key={pref.id} className="prefs-turn-option">
                    <input
                      type="checkbox"
                      checked={checked}
                      disabled={disabled}
                      onChange={(event) => {
                        const include = event.target.checked;
                        setExcludedPrefIds((prev) =>
                          include ? prev.filter((id) => id !== pref.id) : [...prev, pref.id],
                        );
                        setPrepared();
                      }}
                    />
                    <span>{pref.title}</span>
                  </label>
                );
              })}
            </div>
          </div>
        )}
        {details ? (
          <pre tabIndex={0} aria-label={t("conversations.requestDetails")}>
            {details.outgoing}
          </pre>
        ) : pending === "preview" ? (
          <p role="status">{t("common.loading")}</p>
        ) : canPrepare ? (
          <Button unstyled type="button" className="conversation-text-action" onClick={() => void prepare(false)}>
            {t("conversations.previewRequest")}
          </Button>
        ) : (
          <p>{t(employeeScoped ? "conversations.employeePreviewHint" : "conversations.previewHint")}</p>
        )}
      </div>
      {managingModels && (
        <ModelConnections
          session={session}
          onClose={() => {
            setManagingModels(false);
            modelTrigger.current?.focus();
          }}
        />
      )}
      {removing && (
        <Confirmation
          title={t("conversations.remove")}
          confirmLabel={t("conversations.confirmRemove")}
          pending={Boolean(pending)}
          blocked={running}
          onCancel={() => {
            restoreArchiveFocus.current = true;
            setRemoving(false);
          }}
          onConfirm={() => void archive()}
        >
          <p>{t("conversations.removeHint")}</p>
        </Confirmation>
      )}
    </section>
  );
}

function stageBadgeTone(stage: ConversationActivityStage): "neutral" | "accent" | "ok" | "review" | "bad" {
  switch (stage) {
    case "completed":
      return "ok";
    case "failed":
      return "bad";
    case "blocked":
      return "review";
    case "starting":
    case "running":
    case "waiting":
      return "accent";
    default:
      return "neutral";
  }
}

function ConversationActivityDrawer({
  childActivities,
  liveEvents,
  locale,
  running,
  startedAt,
}: {
  childActivities: ConversationChildActivity[];
  liveEvents: ConversationRuntimeEvent[];
  locale: string;
  running: boolean;
  startedAt?: string;
}) {
  const { t } = useTranslation();
  const runningCount = childActivities.filter(
    (item) => item.status === "starting" || item.status === "running" || item.status === "waiting",
  ).length;
  const queuedCount = childActivities.filter((item) => item.status === "queued").length;
  const blockedCount = childActivities.filter((item) => item.status === "blocked").length;
  const failedCount = childActivities.filter((item) => item.status === "failed").length;
  const summaryParts: string[] = [];
  if (childActivities.length > 0) {
    summaryParts.push(t("conversations.activity.subAgents", { count: childActivities.length }));
    if (runningCount) summaryParts.push(t("conversations.activity.runningCount", { count: runningCount }));
    if (queuedCount) summaryParts.push(t("conversations.activity.queuedCount", { count: queuedCount }));
    if (blockedCount) summaryParts.push(t("conversations.activity.blockedCount", { count: blockedCount }));
    if (failedCount) summaryParts.push(t("conversations.activity.failedCount", { count: failedCount }));
  } else if (liveEvents.length > 0) {
    const latest = liveEvents[liveEvents.length - 1]!;
    summaryParts.push(t("conversations.activity.runtimeTitle"));
    summaryParts.push(t(`conversations.liveStages.${latest.stage}`, { defaultValue: latest.stage }));
  }

  return (
    <details className="conversation-activity-panel">
      <summary className="conversation-activity-summary">
        <span>{summaryParts.join(" · ")}</span>
        {running && startedAt && <ReplyElapsed start={startedAt} locale={locale} />}
      </summary>
      <div className="conversation-activity-body">
        {childActivities.length > 0 && (
          <div className="conversation-activity-section">
            <h4 className="conversation-activity-heading">{t("conversations.activity.subAgentsHeading")}</h4>
            <ul className="conversation-child-list">
              {childActivities.map((child) => (
                <li key={child.id} className="conversation-child-item">
                  <div className="conversation-child-head">
                    <span className="conversation-child-work">{child.assigned_work}</span>
                    <Badge tone={stageBadgeTone(child.status)}>
                      {t(`conversations.liveStages.${child.status}`, { defaultValue: child.status })}
                    </Badge>
                    <Badge tone="neutral">{child.agent_name}</Badge>
                    {child.updated_at && (
                      <time className="conversation-child-time" dateTime={child.updated_at}>
                        {timeText(locale, child.updated_at, true)}
                      </time>
                    )}
                  </div>
                  {child.latest_event && <p className="conversation-child-message">{child.latest_event}</p>}
                </li>
              ))}
            </ul>
          </div>
        )}
        {liveEvents.length > 0 && (
          <div className="conversation-activity-section">
            <h4 className="conversation-activity-heading">{t("conversations.activity.eventsHeading")}</h4>
            <ol className="conversation-event-list">
              {liveEvents.map((event, index) => (
                <li key={event.id ?? `${event.stage}-${event.at}-${index}`} className="conversation-event-item">
                  <div className="conversation-event-head">
                    <Badge tone={stageBadgeTone(event.stage)}>
                      {t(`conversations.liveStages.${event.stage}`, { defaultValue: event.stage })}
                    </Badge>
                    {event.at && (
                      <time className="conversation-event-time" dateTime={event.at}>
                        {timeText(locale, event.at, true)}
                      </time>
                    )}
                  </div>
                  {event.message && <p className="conversation-event-message">{event.message}</p>}
                </li>
              ))}
            </ol>
          </div>
        )}
      </div>
    </details>
  );
}

function ReplyElapsed({ start, locale }: { start: string; locale: string }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const seconds = Math.max(0, Math.floor((now - Date.parse(start)) / 1000));
  if (!Number.isFinite(seconds)) return null;
  const elapsed = seconds >= 60 ? Math.floor(seconds / 60) : seconds;
  return (
    <span className="chat-send-elapsed" aria-hidden="true">
      {new Intl.NumberFormat(locale, {
        style: "unit",
        unit: seconds >= 60 ? "minute" : "second",
        unitDisplay: "short",
      }).format(elapsed)}
    </span>
  );
}

export function ContextIcon() {
  return (
    <svg viewBox="0 0 16 16" aria-hidden="true">
      <path d="M3.5 8h9 M8 3.5v9" />
    </svg>
  );
}

function Confirmation({
  title,
  confirmLabel,
  pending,
  blocked,
  onCancel,
  onConfirm,
  children,
}: {
  title: string;
  confirmLabel: string;
  pending: boolean;
  blocked: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);
  function dismiss() {
    ref.current?.close();
    onCancel();
  }
  return (
    <dialog
      ref={ref}
      className="conversation-confirmation"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        if (!pending) dismiss();
      }}
    >
      <h3 id={titleId}>{title}</h3>
      {children}
      <div className="choices">
        <Button unstyled type="button" className="button" disabled={pending} onClick={dismiss}>
          {t("common.cancel")}
        </Button>
        <Button unstyled type="button" className="button primary" disabled={blocked || pending} onClick={onConfirm}>
          {pending ? t("conversations.working") : confirmLabel}
        </Button>
      </div>
    </dialog>
  );
}
