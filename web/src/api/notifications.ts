// SPDX-License-Identifier: Apache-2.0
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";

export type ReminderTargetKind = "chat" | "claim" | "review" | "task" | "workspace";
export type ReminderStatus = "scheduled" | "snoozed" | "fired" | "cancelled";
export type NotificationKind = "reminder_due" | "review_ready" | "decision_needed" | "digest_completed";
export type NotificationChannel = "inbox" | "desktop";

export const NOTIFICATION_EVENTS: readonly NotificationKind[] = [
  "reminder_due",
  "review_ready",
  "decision_needed",
  "digest_completed",
];

export const NOTIFICATION_CHANNELS: readonly NotificationChannel[] = ["inbox", "desktop"];

export const REMINDER_TARGETS: readonly ReminderTargetKind[] = ["workspace", "chat", "claim", "review", "task"];

export type ResearchReminder = {
  id: string;
  workspace_id: string;
  revision: number;
  title: string;
  note: string;
  due_at: string;
  timezone: string;
  target_kind: ReminderTargetKind;
  target_id: string | null;
  target_label: string | null;
  target_href: string;
  status: ReminderStatus;
  snoozed_until: string | null;
  created_at: string;
  updated_at: string;
};

export type ResearchNotification = {
  id: string;
  workspace_id: string;
  dedupe_key: string;
  kind: NotificationKind;
  title: string;
  body: string;
  target_kind: string;
  target_id: string | null;
  target_label: string | null;
  target_href: string;
  occurred_at: string;
  read_at: string | null;
  dismissed_at: string | null;
  created_at: string;
};

export type NotificationPreferences = {
  enabled_events: NotificationKind[];
  channels: NotificationChannel[];
  updated_at: string | null;
};

export type NotificationsInbox = {
  workspace_id: string;
  unread_count: number;
  reminders: ResearchReminder[];
  notifications: ResearchNotification[];
  preferences: NotificationPreferences;
};

export type SaveReminderPayload = {
  id?: string;
  revision?: number;
  title: string;
  note?: string;
  due_at: string;
  timezone?: string;
  target_kind?: ReminderTargetKind;
  target_id?: string | null;
  target_label?: string | null;
  target_href?: string;
};

const ROOT = "/api/notifications";
export const notificationsKey = (session: string) => ["notifications", session];

export function useNotificationsInbox(session: string, enabled = true) {
  return useQuery({
    queryKey: notificationsKey(session),
    enabled,
    retry: false,
    queryFn: ({ signal }) => api<NotificationsInbox>(session, ROOT, { signal }),
  });
}

export function useNotificationActions(session: string) {
  const queries = useQueryClient();
  const refresh = () => queries.invalidateQueries({ queryKey: notificationsKey(session) });

  const saveReminder = useMutation({
    mutationFn: (payload: SaveReminderPayload) =>
      api<{ reminder: ResearchReminder }>(session, `${ROOT}/reminders/save`, { data: payload }),
    onSuccess: () => void refresh(),
  });

  const snoozeReminder = useMutation({
    mutationFn: (payload: { id: string; minutes?: number; until?: string }) =>
      api<{ reminder: ResearchReminder }>(session, `${ROOT}/reminders/snooze`, { data: payload }),
    onSuccess: () => void refresh(),
  });

  const cancelReminder = useMutation({
    mutationFn: (id: string) =>
      api<{ reminder: ResearchReminder }>(session, `${ROOT}/reminders/cancel`, { data: { id } }),
    onSuccess: () => void refresh(),
  });

  const updateState = useMutation({
    mutationFn: (payload: { id: string; action: "read" | "unread" | "dismiss" | "restore" }) =>
      api<{ notification: ResearchNotification }>(session, `${ROOT}/state`, { data: payload }),
    onSuccess: () => void refresh(),
  });

  const savePreferences = useMutation({
    mutationFn: (payload: { enabled_events: NotificationKind[]; channels: NotificationChannel[] }) =>
      api<{ preferences: NotificationPreferences }>(session, `${ROOT}/preferences`, { data: payload }),
    onSuccess: () => void refresh(),
  });

  return { saveReminder, snoozeReminder, cancelReminder, updateState, savePreferences };
}
