// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";
import type { WorkingPreference } from "../src/api/workingPreferences";

const WORKSPACE_ID = "11500000-0000-4000-8000-000000000099";
const THREAD_ID = "11500000-0000-4000-8000-000000000088";

test("manages stated and inferred working preferences and selects context in a conversation", async ({ page }) => {
  let learningEnabled = true;
  let preferences: WorkingPreference[] = [
    {
      id: "11500000-0000-4000-8000-000000000201",
      revision: 1,
      scope: "project",
      workspace_id: WORKSPACE_ID,
      kind: "inferred",
      category: "evidence",
      title: "Show exact lemma receipt before summarizing",
      instruction: "Always show the exact Lean receipt identifier before summarizing.",
      enabled: true,
      source_type: "conversation",
      source_thread_id: THREAD_ID,
      source_thread_title: "Monotonicity check",
      source_excerpt: "Always show the exact Lean receipt identifier before summarizing.",
      created_at: "2026-08-12T09:00:00Z",
      updated_at: "2026-08-12T09:00:00Z",
    },
  ];

  await page.route("**/api/working-preferences", (route) =>
    route.fulfill({ json: { workspace_id: WORKSPACE_ID, learning_enabled: learningEnabled, preferences } }),
  );
  await page.route("**/api/working-preferences/save", (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    if (body.id) {
      preferences = preferences.map((item) =>
        item.id === body.id
          ? {
              ...item,
              revision: item.revision + 1,
              title: String(body.title),
              instruction: String(body.instruction),
              scope: body.scope as "project" | "global",
              kind: body.promote ? "explicit" : item.kind,
            }
          : item,
      );
      return route.fulfill({ json: { preference: preferences.find((item) => item.id === body.id) } });
    }
    const created: WorkingPreference = {
      id: "11500000-0000-4000-8000-000000000202",
      revision: 1,
      scope: body.scope as "project" | "global",
      workspace_id: body.scope === "project" ? WORKSPACE_ID : null,
      kind: "explicit",
      category: "communication",
      title: String(body.title),
      instruction: String(body.instruction),
      enabled: true,
      source_type: "manual",
      source_thread_id: null,
      source_thread_title: null,
      source_excerpt: null,
      created_at: "2026-08-12T10:00:00Z",
      updated_at: "2026-08-12T10:00:00Z",
    };
    preferences = [created, ...preferences];
    return route.fulfill({ json: { preference: created } });
  });
  await page.route("**/api/working-preferences/learning", (route) => {
    const body = route.request().postDataJSON() as { learning_enabled: boolean };
    learningEnabled = body.learning_enabled;
    return route.fulfill({ json: { workspace_id: WORKSPACE_ID, learning_enabled: learningEnabled } });
  });

  await page.goto("/#session=fixture");
  await page.evaluate(() => {
    window.location.hash = "#chat/preferences";
  });

  await expect(page.getByRole("heading", { name: "Working preferences" })).toBeVisible();
  await expect(page.getByText("Show exact lemma receipt before summarizing")).toBeVisible();
  await expect(page.getByText("Inferred pattern", { exact: true })).toBeVisible();

  await page.getByRole("button", { name: "Add preference" }).click();
  await page.getByLabel("Short title").fill("Conclusion first");
  await page.getByLabel("Preference rule").fill("Lead with the direct conclusion before derivations.");
  await page.getByRole("button", { name: "All projects" }).click();
  await page.getByRole("button", { name: "Save preference" }).click();

  await expect(page.getByText("Conclusion first")).toBeVisible();
  await page.getByRole("button", { name: "Learning on" }).click();
  await expect(page.getByRole("button", { name: "Learning paused" })).toBeVisible();
});
