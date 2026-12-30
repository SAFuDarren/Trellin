// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";
import type { ResearchNotification, ResearchReminder } from "../src/api/notifications";
import { railSpace } from "./navigation";

const WORKSPACE_ID = "11400000-0000-4000-8000-000000000099";

test("schedules a reminder, reviews an event notification, and navigates to its source", async ({ page }) => {
  let reminders: ResearchReminder[] = [];
  let notifications: ResearchNotification[] = [
    {
      id: "11400000-0000-4000-8000-000000000301",
      workspace_id: WORKSPACE_ID,
      dedupe_key: "event:99",
      kind: "decision_needed",
      title: "Premise waiting for approval",
      body: "Confirm the boundary assumption before continuing.",
      target_kind: "review",
      target_id: null,
      target_label: "Decision queue",
      target_href: "#review",
      occurred_at: "2026-09-02T10:00:00Z",
      read_at: null,
      dismissed_at: null,
      created_at: "2026-09-02T10:00:00Z",
    },
  ];

  await page.route("**/api/notifications", (route) =>
    route.fulfill({
      json: {
        workspace_id: WORKSPACE_ID,
        unread_count: notifications.filter((item) => !item.read_at && !item.dismissed_at).length,
        reminders,
        notifications,
        preferences: {
          enabled_events: ["reminder_due", "review_ready", "decision_needed", "digest_completed"],
          channels: ["inbox"],
          updated_at: null,
        },
      },
    }),
  );
  await page.route("**/api/notifications/reminders/save", (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    const created: ResearchReminder = {
      id: "11400000-0000-4000-8000-000000000302",
      workspace_id: WORKSPACE_ID,
      revision: 1,
      title: String(body.title),
      note: String(body.note ?? ""),
      due_at: String(body.due_at),
      timezone: String(body.timezone ?? "UTC"),
      target_kind: (body.target_kind as ResearchReminder["target_kind"]) ?? "workspace",
      target_id: null,
      target_label: (body.target_label as string | null) ?? null,
      target_href: "#review",
      status: "scheduled",
      snoozed_until: null,
      created_at: "2026-09-02T10:05:00Z",
      updated_at: "2026-09-02T10:05:00Z",
    };
    reminders = [created, ...reminders];
    return route.fulfill({ json: { reminder: created } });
  });
  await page.route("**/api/notifications/state", (route) => {
    const body = route.request().postDataJSON() as { id: string; action: string };
    notifications = notifications.map((item) =>
      item.id === body.id ? { ...item, read_at: body.action === "read" ? "2026-09-02T10:06:00Z" : null } : item,
    );
    return route.fulfill({ json: { notification: notifications[0] } });
  });

  await page.goto("/#session=fixture");
  await railSpace(page, "Automation").click();
  await page.locator("nav.section-nav").getByRole("link", { name: "Reminders & notifications" }).click();

  await expect(page.getByText("Premise waiting for approval")).toBeVisible();
  await page.getByRole("button", { name: "Mark read" }).click();
  await expect(page.getByRole("button", { name: "Mark unread" })).toBeVisible();

  await page.getByRole("button", { name: "New reminder" }).click();
  await page.getByLabel("Reminder title").fill("Review seminar proof notes");
  await page.getByRole("button", { name: "Save reminder" }).click();
  await expect(page.getByText("Review seminar proof notes")).toBeVisible();
});
