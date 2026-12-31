// SPDX-License-Identifier: Apache-2.0
import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  NOTIFICATION_CHANNELS,
  NOTIFICATION_EVENTS,
  REMINDER_TARGETS,
  useNotificationActions,
  useNotificationsInbox,
  type NotificationChannel,
  type NotificationKind,
  type ReminderStatus,
  type ReminderTargetKind,
  type ResearchReminder,
} from "../api/notifications";
import { Badge, type BadgeTone } from "../ui/Badge";
import { Button } from "../ui/Button";
import { EmptyState } from "../ui/EmptyState";
import { Field } from "../ui/Field";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { Tabs } from "../ui/Tabs";
import { timeText } from "../workbench/text";
import "../styles/notifications-inbox.css";

type MainTab = "inbox" | "reminders" | "preferences";
type InboxFilter = "active" | "unread" | "dismissed";

type ReminderDraft = {
  id?: string;
  revision: number;
  title: string;
  note: string;
  dueLocal: string;
  targetKind: ReminderTargetKind;
  targetId: string;
  targetLabel: string;
};

function defaultLocalDue(): string {
  const date = new Date(Date.now() + 60 * 60 * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function isoToLocalInput(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return defaultLocalDue();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function emptyDraft(): ReminderDraft {
  return {
    revision: 0,
    title: "",
    note: "",
    dueLocal: defaultLocalDue(),
    targetKind: "workspace",
    targetId: "",
    targetLabel: "",
  };
}

function draftFromReminder(reminder: ResearchReminder): ReminderDraft {
  return {
    id: reminder.id,
    revision: reminder.revision,
    title: reminder.title,
    note: reminder.note,
    dueLocal: isoToLocalInput(reminder.snoozed_until ?? reminder.due_at),
    targetKind: reminder.target_kind,
    targetId: reminder.target_id ?? "",
    targetLabel: reminder.target_label ?? "",
  };
}

function reminderTone(status: ReminderStatus): BadgeTone {
  switch (status) {
    case "scheduled":
      return "accent";
    case "snoozed":
      return "review";
    case "fired":
      return "ok";
    case "cancelled":
      return "neutral";
  }
}

function notificationTone(kind: NotificationKind): BadgeTone {
  switch (kind) {
    case "decision_needed":
      return "review";
    case "review_ready":
      return "ok";
    case "reminder_due":
      return "accent";
    case "digest_completed":
      return "neutral";
  }
}

export function NotificationsInboxView({ session }: { session: string }) {
  const { t, i18n } = useTranslation();
  const query = useNotificationsInbox(session);
  const actions = useNotificationActions(session);
  const [tab, setTab] = useState<MainTab>("inbox");
  const [inboxFilter, setInboxFilter] = useState<InboxFilter>("active");
  const [draft, setDraft] = useState<ReminderDraft | null>(null);
  const [formError, setFormError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const notifications = useMemo(() => query.data?.notifications ?? [], [query.data?.notifications]);
  const reminders = useMemo(() => query.data?.reminders ?? [], [query.data?.reminders]);
  const unreadCount = query.data?.unread_count ?? 0;
  const preferences = query.data?.preferences;

  const visibleNotifications = useMemo(() => {
    return notifications.filter((item) => {
      if (inboxFilter === "dismissed") return Boolean(item.dismissed_at);
      if (inboxFilter === "unread") return !item.dismissed_at && !item.read_at;
      return !item.dismissed_at;
    });
  }, [inboxFilter, notifications]);

  async function handleSaveReminder(event: React.FormEvent) {
    event.preventDefault();
    if (!draft) return;
    const title = draft.title.trim();
    if (!title) {
      setFormError(t("notifications.errors.titleRequired"));
      return;
    }
    const parsedDate = new Date(draft.dueLocal);
    if (!draft.dueLocal || Number.isNaN(parsedDate.getTime())) {
      setFormError(t("notifications.errors.dueRequired"));
      return;
    }
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
    setFormError(null);
    setNotice(null);
    try {
      await actions.saveReminder.mutateAsync({
        ...(draft.id ? { id: draft.id } : {}),
        revision: draft.revision,
        title,
        note: draft.note.trim(),
        due_at: parsedDate.toISOString(),
        timezone: tz,
        target_kind: draft.targetKind,
        target_id: draft.targetId.trim() || null,
        target_label: draft.targetLabel.trim() || null,
      });
      setDraft(null);
      setNotice(t("notifications.notices.reminderSaved"));
      setTab("reminders");
    } catch {
      setFormError(t("notifications.errors.saveFailed"));
    }
  }

  async function toggleEvent(kind: NotificationKind) {
    if (!preferences) return;
    const exists = preferences.enabled_events.includes(kind);
    const nextEvents = exists
      ? preferences.enabled_events.filter((item) => item !== kind)
      : [...preferences.enabled_events, kind];
    await actions.savePreferences.mutateAsync({ enabled_events: nextEvents, channels: preferences.channels });
    setNotice(t("notifications.notices.preferencesSaved"));
  }

  async function toggleChannel(channel: NotificationChannel) {
    if (!preferences) return;
    const exists = preferences.channels.includes(channel);
    const nextChannels = exists
      ? preferences.channels.filter((item) => item !== channel)
      : [...preferences.channels, channel];
    await actions.savePreferences.mutateAsync({ enabled_events: preferences.enabled_events, channels: nextChannels });
    setNotice(t("notifications.notices.preferencesSaved"));
  }

  const mainTabs = [
    {
      id: "inbox",
      label:
        unreadCount > 0 ? t("notifications.tabs.inboxUnread", { count: unreadCount }) : t("notifications.tabs.inbox"),
    },
    { id: "reminders", label: t("notifications.tabs.reminders", { count: reminders.length }) },
    { id: "preferences", label: t("notifications.tabs.preferences") },
  ];

  return (
    <div className="page-body notif-shell">
      <div className="notif-header-bar">
        <Tabs
          label={t("notifications.tabs.label")}
          items={mainTabs}
          value={tab}
          onChange={(id) => setTab(id as MainTab)}
        />
        <div className="notif-actions-row">
          <Button size="compact" loading={query.isFetching} onClick={() => void query.refetch()}>
            {t("notifications.actions.refresh")}
          </Button>
          <Button
            size="compact"
            variant="primary"
            onClick={() => {
              setFormError(null);
              setDraft(emptyDraft());
            }}
          >
            {t("notifications.actions.newReminder")}
          </Button>
        </div>
      </div>

      {notice && (
        <p className="notif-notice" role="status">
          {notice}
        </p>
      )}

      {draft && (
        <form className="notif-editor" onSubmit={(event) => void handleSaveReminder(event)}>
          <h3>{draft.id ? t("notifications.editor.editTitle") : t("notifications.editor.newTitle")}</h3>
          <div className="notif-editor-grid">
            <Field label={t("notifications.editor.titleLabel")}>
              {(props) => (
                <input
                  {...props}
                  type="text"
                  maxLength={160}
                  placeholder={t("notifications.editor.titlePlaceholder")}
                  value={draft.title}
                  onChange={(event) => {
                    setDraft({ ...draft, title: event.target.value });
                    setFormError(null);
                  }}
                />
              )}
            </Field>
            <Field label={t("notifications.editor.dueLabel")} hint={t("notifications.editor.dueHint")}>
              {(props) => (
                <input
                  {...props}
                  type="datetime-local"
                  value={draft.dueLocal}
                  onChange={(event) => {
                    setDraft({ ...draft, dueLocal: event.target.value });
                    setFormError(null);
                  }}
                />
              )}
            </Field>
          </div>
          <div className="notif-choice-row" role="group" aria-label={t("notifications.editor.contextLabel")}>
            <span className="notif-choice-label">{t("notifications.editor.contextLabel")}</span>
            {REMINDER_TARGETS.map((kind) => (
              <Button
                key={kind}
                size="compact"
                aria-pressed={draft.targetKind === kind}
                onClick={() => setDraft({ ...draft, targetKind: kind })}
              >
                {t(`notifications.targets.${kind}`)}
              </Button>
            ))}
          </div>
          <div className="notif-editor-grid">
            <Field label={t("notifications.editor.contextLabelInput")}>
              {(props) => (
                <input
                  {...props}
                  type="text"
                  maxLength={160}
                  placeholder={t("notifications.editor.contextLabelPlaceholder")}
                  value={draft.targetLabel}
                  onChange={(event) => setDraft({ ...draft, targetLabel: event.target.value })}
                />
              )}
            </Field>
            <Field label={t("notifications.editor.noteLabel")}>
              {(props) => (
                <input
                  {...props}
                  type="text"
                  maxLength={500}
                  placeholder={t("notifications.editor.notePlaceholder")}
                  value={draft.note}
                  onChange={(event) => setDraft({ ...draft, note: event.target.value })}
                />
              )}
            </Field>
          </div>
          {formError && (
            <p className="notif-error" role="alert">
              {formError}
            </p>
          )}
          <div className="notif-actions-row">
            <Button type="submit" variant="primary" loading={actions.saveReminder.isPending}>
              {t("notifications.actions.saveReminder")}
            </Button>
            <Button variant="ghost" onClick={() => setDraft(null)}>
              {t("common.cancel")}
            </Button>
          </div>
        </form>
      )}

      {query.isPending ? (
        <LoadingRegion label={t("notifications.loading")}>
          <PlaceholderBar variant="block" height="76px" />
          <PlaceholderBar variant="block" height="76px" />
        </LoadingRegion>
      ) : query.isError ? (
        <LoadError
          message={t("notifications.errors.loadFailed")}
          onRetry={() => void query.refetch()}
          retrying={query.isFetching}
        />
      ) : tab === "inbox" ? (
        <>
          <div className="notif-actions-row" role="group" aria-label={t("notifications.inboxFilter.label")}>
            {(["active", "unread", "dismissed"] as const).map((key) => (
              <Button key={key} size="compact" aria-pressed={inboxFilter === key} onClick={() => setInboxFilter(key)}>
                {t(`notifications.inboxFilter.${key}`)}
              </Button>
            ))}
          </div>
          {visibleNotifications.length === 0 ? (
            <EmptyState
              title={t("notifications.empty.inboxTitle")}
              reason={t("notifications.empty.inboxReason")}
              action={{ label: t("notifications.actions.newReminder"), onClick: () => setDraft(emptyDraft()) }}
            />
          ) : (
            <ul className="notif-list">
              {visibleNotifications.map((item) => {
                const unread = !item.read_at && !item.dismissed_at;
                return (
                  <li key={item.id} className="notif-card" data-unread={unread ? "true" : "false"}>
                    <div className="notif-card-top">
                      <div>
                        <div className="notif-badges">
                          <Badge tone={notificationTone(item.kind)}>{t(`notifications.kinds.${item.kind}`)}</Badge>
                          {unread && <Badge tone="accent">{t("notifications.states.unread")}</Badge>}
                          {item.dismissed_at && <Badge tone="neutral">{t("notifications.states.dismissed")}</Badge>}
                        </div>
                        <h3 className="notif-title">{item.title}</h3>
                      </div>
                      <div className="notif-actions-row">
                        <Button size="compact" href={item.target_href}>
                          {t("notifications.actions.openOrigin")}
                        </Button>
                        {!item.dismissed_at ? (
                          <>
                            <Button
                              size="compact"
                              onClick={() =>
                                void actions.updateState.mutateAsync({
                                  id: item.id,
                                  action: item.read_at ? "unread" : "read",
                                })
                              }
                            >
                              {item.read_at
                                ? t("notifications.actions.markUnread")
                                : t("notifications.actions.markRead")}
                            </Button>
                            <Button
                              size="compact"
                              variant="ghost"
                              onClick={() => void actions.updateState.mutateAsync({ id: item.id, action: "dismiss" })}
                            >
                              {t("notifications.actions.dismiss")}
                            </Button>
                          </>
                        ) : (
                          <Button
                            size="compact"
                            onClick={() => void actions.updateState.mutateAsync({ id: item.id, action: "restore" })}
                          >
                            {t("notifications.actions.restore")}
                          </Button>
                        )}
                      </div>
                    </div>
                    {item.body && <p className="notif-body">{item.body}</p>}
                    <div className="notif-meta">
                      <span>{timeText(i18n.language, item.occurred_at, true)}</span>
                      {item.target_label && <span>{item.target_label}</span>}
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      ) : tab === "reminders" ? (
        reminders.length === 0 ? (
          <EmptyState
            title={t("notifications.empty.remindersTitle")}
            reason={t("notifications.empty.remindersReason")}
            action={{ label: t("notifications.actions.newReminder"), onClick: () => setDraft(emptyDraft()) }}
          />
        ) : (
          <ul className="notif-list">
            {reminders.map((reminder) => (
              <li key={reminder.id} className="notif-card" data-status={reminder.status}>
                <div className="notif-card-top">
                  <div>
                    <div className="notif-badges">
                      <Badge tone={reminderTone(reminder.status)}>
                        {t(`notifications.reminderStates.${reminder.status}`)}
                      </Badge>
                      <Badge tone="neutral">{t(`notifications.targets.${reminder.target_kind}`)}</Badge>
                    </div>
                    <h3 className="notif-title">{reminder.title}</h3>
                  </div>
                  <div className="notif-actions-row">
                    <Button size="compact" href={reminder.target_href}>
                      {t("notifications.actions.openOrigin")}
                    </Button>
                    {reminder.status !== "cancelled" && (
                      <>
                        <Button size="compact" onClick={() => setDraft(draftFromReminder(reminder))}>
                          {t("notifications.actions.edit")}
                        </Button>
                        <Button
                          size="compact"
                          onClick={() => void actions.snoozeReminder.mutateAsync({ id: reminder.id, minutes: 60 })}
                        >
                          {t("notifications.actions.snoozeHour")}
                        </Button>
                        <Button
                          size="compact"
                          variant="danger"
                          onClick={() => void actions.cancelReminder.mutateAsync(reminder.id)}
                        >
                          {t("notifications.actions.cancelReminder")}
                        </Button>
                      </>
                    )}
                  </div>
                </div>
                {reminder.note && <p className="notif-body">{reminder.note}</p>}
                <div className="notif-meta">
                  <span>
                    {t("notifications.dueAt", {
                      time: timeText(i18n.language, reminder.snoozed_until ?? reminder.due_at, true),
                      tz: reminder.timezone,
                    })}
                  </span>
                  {reminder.target_label && <span>{reminder.target_label}</span>}
                </div>
              </li>
            ))}
          </ul>
        )
      ) : (
        <div className="notif-prefs-card">
          <section className="notif-prefs-section">
            <h3>{t("notifications.prefs.eventsTitle")}</h3>
            <p className="notif-body">{t("notifications.prefs.eventsHint")}</p>
            <div className="notif-choice-row" role="group" aria-label={t("notifications.prefs.eventsTitle")}>
              {NOTIFICATION_EVENTS.map((kind) => (
                <Button
                  key={kind}
                  size="compact"
                  aria-pressed={Boolean(preferences?.enabled_events.includes(kind))}
                  onClick={() => void toggleEvent(kind)}
                >
                  {t(`notifications.kinds.${kind}`)}
                </Button>
              ))}
            </div>
          </section>
          <section className="notif-prefs-section">
            <h3>{t("notifications.prefs.channelsTitle")}</h3>
            <p className="notif-body">{t("notifications.prefs.channelsHint")}</p>
            <div className="notif-choice-row" role="group" aria-label={t("notifications.prefs.channelsTitle")}>
              {NOTIFICATION_CHANNELS.map((channel) => (
                <Button
                  key={channel}
                  size="compact"
                  aria-pressed={Boolean(preferences?.channels.includes(channel))}
                  onClick={() => void toggleChannel(channel)}
                >
                  {t(`notifications.channels.${channel}`)}
                </Button>
              ))}
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
