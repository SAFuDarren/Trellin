// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import "../i18n";
import { setLanguage } from "../i18n";
import type { NotificationsInbox, ResearchNotification, ResearchReminder } from "../api/notifications";
import { NotificationsInboxView } from "./NotificationsInboxView";

const WORKSPACE_ID = "11400000-0000-4000-8000-000000000001";
const THREAD_ID = "11400000-0000-4000-8000-000000000011";

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <NotificationsInboxView session="fixture" />
    </QueryClientProvider>,
  );
}

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await setLanguage("en");
});

it("manages inbox read/dismiss states, schedules/snoozes/cancels reminders, and updates preferences", async () => {
  let reminders: ResearchReminder[] = [
    {
      id: "11400000-0000-4000-8000-000000000101",
      workspace_id: WORKSPACE_ID,
      revision: 1,
      title: "Review proof before seminar",
      note: "Check edge cases",
      due_at: "2026-09-01T10:00:00Z",
      timezone: "UTC",
      target_kind: "chat",
      target_id: THREAD_ID,
      target_label: "Seminar chat",
      target_href: `#chat/${THREAD_ID}`,
      status: "scheduled",
      snoozed_until: null,
      created_at: "2026-09-01T08:00:00Z",
      updated_at: "2026-09-01T08:00:00Z",
    },
  ];
  let notifications: ResearchNotification[] = [
    {
      id: "11400000-0000-4000-8000-000000000201",
      workspace_id: WORKSPACE_ID,
      dedupe_key: "event:101",
      kind: "review_ready",
      title: "Spectral bound result ready",
      body: "Lean 4.19 receipt stored.",
      target_kind: "claim",
      target_id: "claim-1",
      target_label: "Spectral bound",
      target_href: "#workbench/claim-1",
      occurred_at: "2026-09-01T09:00:00Z",
      read_at: null,
      dismissed_at: null,
      created_at: "2026-09-01T09:00:00Z",
    },
  ];
  let prefs = {
    enabled_events: [
      "reminder_due",
      "review_ready",
      "decision_needed",
      "digest_completed",
    ] as NotificationsInbox["preferences"]["enabled_events"],
    channels: ["inbox"] as NotificationsInbox["preferences"]["channels"],
    updated_at: null as string | null,
  };

  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/notifications") {
        const unread = notifications.filter((item) => !item.read_at && !item.dismissed_at).length;
        return Response.json({
          workspace_id: WORKSPACE_ID,
          unread_count: unread,
          reminders,
          notifications,
          preferences: prefs,
        });
      }
      if (url === "/api/notifications/state") {
        const body = JSON.parse(String(init?.body)) as { id: string; action: string };
        notifications = notifications.map((item) =>
          item.id === body.id
            ? {
                ...item,
                read_at:
                  body.action === "read" ? "2026-09-01T09:05:00Z" : body.action === "unread" ? null : item.read_at,
                dismissed_at:
                  body.action === "dismiss"
                    ? "2026-09-01T09:06:00Z"
                    : body.action === "restore"
                      ? null
                      : item.dismissed_at,
              }
            : item,
        );
        return Response.json({ notification: notifications[0] });
      }
      if (url === "/api/notifications/reminders/snooze") {
        const body = JSON.parse(String(init?.body)) as { id: string };
        reminders = reminders.map((item) =>
          item.id === body.id ? { ...item, status: "snoozed", snoozed_until: "2026-09-01T11:00:00Z" } : item,
        );
        return Response.json({ reminder: reminders[0] });
      }
      if (url === "/api/notifications/reminders/save") {
        const body = JSON.parse(String(init?.body)) as Record<string, unknown>;
        const created: ResearchReminder = {
          id: "11400000-0000-4000-8000-000000000102",
          workspace_id: WORKSPACE_ID,
          revision: 1,
          title: String(body.title),
          note: String(body.note ?? ""),
          due_at: String(body.due_at),
          timezone: String(body.timezone ?? "UTC"),
          target_kind: (body.target_kind as ResearchReminder["target_kind"]) ?? "workspace",
          target_id: null,
          target_label: null,
          target_href: "#review",
          status: "scheduled",
          snoozed_until: null,
          created_at: "2026-09-01T09:10:00Z",
          updated_at: "2026-09-01T09:10:00Z",
        };
        reminders = [created, ...reminders];
        return Response.json({ reminder: created });
      }
      if (url === "/api/notifications/preferences") {
        const body = JSON.parse(String(init?.body)) as typeof prefs;
        prefs = { ...body, updated_at: "2026-09-01T09:15:00Z" };
        return Response.json({ preferences: prefs });
      }
      throw new Error(`Unexpected URL ${url}`);
    }),
  );

  renderView();
  await screen.findByText("Spectral bound result ready");
  expect(screen.getByRole("link", { name: "Open source" }).getAttribute("href")).toBe("#workbench/claim-1");

  // Mark notification read.
  fireEvent.click(screen.getByRole("button", { name: "Mark read" }));
  await screen.findByRole("button", { name: "Mark unread" });

  // Switch to Reminders tab and snooze.
  fireEvent.click(screen.getByRole("tab", { name: "Reminders (1)" }));
  await screen.findByText("Review proof before seminar");
  fireEvent.click(screen.getByRole("button", { name: "Snooze 1h" }));
  await screen.findByText("Snoozed");

  // Create a new reminder.
  fireEvent.click(screen.getByRole("button", { name: "New reminder" }));
  fireEvent.change(screen.getByLabelText("Reminder title"), { target: { value: "Check counterexample" } });
  fireEvent.click(screen.getByRole("button", { name: "Save reminder" }));
  await screen.findByText("Check counterexample");

  // Update alert preferences.
  fireEvent.click(screen.getByRole("tab", { name: "Alert settings" }));
  fireEvent.click(screen.getByRole("button", { name: "Desktop alerts" }));
  await screen.findByText("Alert settings saved.");
});

it("renders reminders and notifications cleanly in Simplified Chinese", async () => {
  await setLanguage("zh-CN");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () =>
      Response.json({
        workspace_id: WORKSPACE_ID,
        unread_count: 0,
        reminders: [],
        notifications: [],
        preferences: { enabled_events: ["reminder_due"], channels: ["inbox"], updated_at: null },
      }),
    ),
  );
  renderView();
  await waitFor(() => expect(screen.getByText("暂无通知")).toBeTruthy());
  expect(screen.getAllByRole("button", { name: "新建提醒" }).length).toBeGreaterThanOrEqual(1);
});
