import { expect, test, type Page, type Route } from "@playwright/test";
import type { InboxItem } from "../src/api/sections";
import { FIXTURE_CLAIM_TITLE } from "./project-map";
import { railSpace } from "./navigation";

// Waiting items open over the board (#345). Claims open in a reading area (#346).

const EVIDENCE = "77777777-7777-4777-8777-777777777777";
const WORKSPACE = "11111111-2222-4333-8444-555555555555";
const panel = (page: Page) => page.locator("nav.section-nav");
const waiting = (page: Page) => panel(page).locator(".waiting-row");
const peek = (page: Page) => page.locator(".work-peek");
const reader = (page: Page) => page.locator(".claim-reader");
const fixtureCard = (page: Page) => page.locator(".lane-card-toggle").filter({ hasText: FIXTURE_CLAIM_TITLE });

async function openWork(page: Page) {
  await page.goto("/#session=fixture");
  await railSpace(page, "Work").click();
  await expect(page).toHaveURL(/#claims$/);
}

test.beforeEach(async ({ page, request }) => {
  await request.post("/__reset", { data: {} });
  await page.addInitScript(() => {
    if (sessionStorage.getItem("work-panel-test")) return;
    sessionStorage.setItem("work-panel-test", "1");
    localStorage.removeItem("trellin.work.pinned");
    for (const key of Object.keys(localStorage)) {
      if (key.startsWith("trellin.work.pinned.v2.")) localStorage.removeItem(key);
    }
    localStorage.removeItem("trellin.claims.display");
    localStorage.removeItem("trellin.work.panel.folded");
    localStorage.removeItem("research-multiplier-workbench-layout");
  });
});

test("the Work panel lists waiting items, views with counts and records", async ({ page }) => {
  await openWork(page);
  await expect(panel(page).getByText("Needs you · 2")).toBeVisible();
  await expect(waiting(page)).toHaveCount(2);
  // Actions stay hidden until a row is hovered or focused.
  const first = waiting(page).first();
  await expect(first.getByRole("button", { name: "Handle" })).toBeHidden();
  await first.hover();
  await expect(first.getByRole("button", { name: "Handle" })).toBeVisible();
  await expect(first.getByRole("link", { name: "Open page" })).toBeVisible();

  const views = panel(page).locator(".work-views");
  await expect(views.getByRole("link", { name: /^All claims/ })).toHaveAttribute("aria-current", "page");
  await expect(views.getByRole("link", { name: /^All claims/ })).toContainText("5");
  await views.getByRole("link", { name: /^Running work/ }).click();
  await expect(page).toHaveURL(/#claims\/running$/);
  await expect(views.getByRole("link", { name: /^Running work/ })).toHaveAttribute("aria-current", "page");

  const records = panel(page).locator(".work-records");
  await expect(records.getByRole("link")).toHaveText([
    /^Decision records/,
    /^Research issues/,
    /^Agent tasks/,
    /^Results/,
    /^Library/,
    /^Learning/,
  ]);
  await records.getByRole("link", { name: /^Decision records/ }).click();
  await expect(page).toHaveURL(/#review/);
  await expect(panel(page).getByText("Needs you · 2")).toBeVisible();
});

test("Handle opens a waiting item large, J and K move through the list, and Escape closes it", async ({ page }) => {
  await openWork(page);
  await panel(page).getByRole("button", { name: "Go through" }).click();
  await expect(peek(page)).toBeVisible();
  await expect(peek(page)).toContainText("1 of 2");
  await expect(peek(page).getByRole("button", { name: "Approve and next" })).toBeVisible();
  await expect(page.locator(".research-lanes")).toBeVisible();

  await page.keyboard.press("j");
  await expect(peek(page)).toContainText("2 of 2");
  await expect(peek(page).getByRole("button", { name: "Next (J)" })).toBeDisabled();
  await page.keyboard.press("k");
  await expect(peek(page)).toContainText("1 of 2");

  // Typing in the form does not move through the list.
  await peek(page).getByLabel("Reason", { exact: true }).fill("jk");
  await expect(peek(page)).toContainText("1 of 2");
  await peek(page).getByLabel("Reason", { exact: true }).press("Escape");
  await page.locator("main").click({ position: { x: 5, y: 5 } });
  await page.keyboard.press("Escape");
  await expect(peek(page)).toHaveCount(0);
});

async function openWaitingReview(page: Page) {
  await openWork(page);
  await waiting(page).getByRole("button", { name: FIXTURE_CLAIM_TITLE }).click();
  await expect(peek(page)).toContainText("1 of 2");
  await expect(panel(page).getByText("Needs you · 2")).toBeVisible();
}

async function expectNextItem(page: Page, receipt: string) {
  await expect(peek(page).getByRole("status").filter({ hasText: receipt })).toBeVisible();
  await expect(peek(page)).toContainText("1 of 1");
  await expect(peek(page)).not.toContainText("reverseZeroAdd");
  await expect(panel(page).getByText("Needs you · 1")).toBeVisible();
}

for (const [decision, label, reason, receipt] of [
  ["approve", "Approve and next", "Scope matches.", "Approved and recorded."],
  ["return", "Return", "Recheck the scope.", "Returned with your note."],
] as const) {
  test(`the panel records ${decision} with the entered name and moves to the next item`, async ({ page }) => {
    await openWaitingReview(page);
    const actor = "Fixture researcher";
    await peek(page).getByLabel("Your name").fill(actor);
    await peek(page).getByLabel("Reason", { exact: true }).fill(reason);
    const sent = page.waitForRequest((request) => request.method() === "POST" && request.url().endsWith("/api/review"));
    await peek(page).getByRole("button", { name: label, exact: true }).click();
    expect((await sent).postDataJSON()).toEqual({ evidence_id: EVIDENCE, action: decision, actor, reason });
    await expectNextItem(page, receipt);
  });

  test(`the panel waits for the bound researcher's ${decision} decision before advancing`, async ({ page }) => {
    const attempts: Route[] = [];
    let recorded = false;
    await page.route("**/api/inbox", async (route) => {
      const response = await route.fetch();
      const inbox = await response.json();
      if (recorded) inbox.items = inbox.items.filter((item: InboxItem) => item.item_id !== EVIDENCE);
      inbox.review_identity = { workspace_id: WORKSPACE, display_name: "Fixture researcher" };
      await route.fulfill({ response, json: inbox });
    });
    await page.route(`**/api/v1/workspaces/${WORKSPACE}/evidence/${EVIDENCE}/reviews`, (route) => {
      attempts.push(route);
    });
    await openWaitingReview(page);
    await expect(peek(page).getByText("Recorded by Fixture researcher", { exact: true })).toBeVisible();
    await expect(peek(page).getByLabel("Your name")).toHaveCount(0);
    const submit = peek(page).getByRole("button", { name: label, exact: true });
    await submit.click();
    await expect(peek(page).getByText("Add a reason first.", { exact: true })).toBeVisible();
    expect(attempts).toHaveLength(0);

    const note = peek(page).getByLabel("Reason", { exact: true });
    await note.fill(reason);
    await submit.click();
    await expect.poll(() => attempts.length).toBe(1);
    await expect(submit).toBeDisabled();
    await expect(panel(page).getByText("Needs you · 2")).toBeVisible();
    await attempts[0]!.fulfill({ status: 503, json: { error: "Review unavailable" } });
    await expect(peek(page)).toContainText("Check the review history before trying again.");
    await expect(peek(page)).not.toContainText("Review unavailable");
    await expect(note).toHaveValue(reason);
    await expect(panel(page).getByText("Needs you · 2")).toBeVisible();

    await submit.click();
    await expect.poll(() => attempts.length).toBe(2);
    const key = attempts[0]!.request().headers()["idempotency-key"];
    expect(key).toMatch(/^[a-f0-9-]{36}$/);
    for (const attempt of attempts) {
      expect(attempt.request().method()).toBe("POST");
      expect(attempt.request().postDataJSON()).toEqual({ decision, reason });
      expect(attempt.request().headers()["x-rm-session"]).toBe("fixture");
      expect(attempt.request().headers()["idempotency-key"]).toBe(key);
    }
    recorded = true;
    await attempts[1]!.fulfill({ status: 201, json: { id: "decision-one", user_id: "fixture-user" } });
    await expectNextItem(page, receipt);
  });
}

test("a claim pinned in the reading area reopens there after a reload", async ({ page }) => {
  await openWork(page);
  await fixtureCard(page).click();
  await expect(reader(page).locator(".claim-reader-title")).toHaveText(FIXTURE_CLAIM_TITLE);
  await expect(peek(page)).toHaveCount(0);
  await reader(page).getByRole("button", { name: "Pin", exact: true }).click();
  await expect(reader(page).getByRole("button", { name: "Unpin" })).toHaveAttribute("aria-pressed", "true");
  const pin = panel(page).locator(".work-pins .work-pin");
  await expect(pin).toHaveCount(1);
  await expect(pin).toContainText(FIXTURE_CLAIM_TITLE);

  await page.keyboard.press("Escape");
  await expect(reader(page)).toHaveCount(0);
  await page.reload();
  await pin.click();
  await expect(reader(page).locator(".claim-reader-title")).toHaveText(FIXTURE_CLAIM_TITLE);
});

test("pins support tasks, keyboard toggle, missing-record removal, and project isolation (#301)", async ({ page }) => {
  const workspaceA = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa";
  const workspaceB = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
  const taskId = "11111111-aaaa-4111-8111-111111111111";
  const missingTaskId = "22222222-aaaa-4222-8222-222222222222";
  const task = {
    id: taskId,
    title: "Check pinned boundary lemma",
    agent_id: null,
    agent_name: "Formal Reviewer",
    mode: "review",
    status: "delivered",
    created_at: "2026-11-20T10:00:00Z",
    updated_at: "2026-11-20T10:05:00Z",
    delivery_sha256: "a".repeat(64),
    predecessor_id: null,
    error: null,
  };
  await page.route("**/api/agent-work*", (route) => {
    const url = new URL(route.request().url());
    const session = route.request().headers()["x-rm-session"];
    const requested = url.searchParams.get("task");
    if (requested) {
      if (requested === taskId && session !== "project-b") {
        return route.fulfill({
          json: {
            task: {
              ...task,
              instructions: "Verify boundary.",
              delivery: { kind: "review", summary: "OK.", body: "Checked.", checks: [] },
              review: null,
            },
          },
        });
      }
      return route.fulfill({ status: 404, json: { error: "agent_work.not_found" } });
    }
    return route.fulfill({ json: { available: true, tasks: session === "project-b" ? [] : [task] } });
  });
  await page.route("**/api/inbox", async (route) => {
    const session = route.request().headers()["x-rm-session"];
    const response = await route.fetch();
    const data = await response.json();
    const workspaceId = session === "project-b" ? workspaceB : workspaceA;
    await route.fulfill({
      response,
      json: {
        ...data,
        review_identity: { ...(data.review_identity ?? {}), workspace_id: workspaceId },
      },
    });
  });

  await page.goto("/#session=project-a");
  await page.evaluate(
    ([ws, missingId]) => {
      localStorage.setItem(
        `trellin.work.pinned.v2.${encodeURIComponent(ws!)}`,
        JSON.stringify([{ kind: "task", id: missingId, label: "Deleted task" }]),
      );
      location.hash = `#agent-work/${"11111111-aaaa-4111-8111-111111111111"}`;
    },
    [workspaceA, missingTaskId],
  );
  // Missing pinned record stays visible with a removable unpin button and link back to Work.
  const missingRow = panel(page).locator('.work-pin-row[data-missing="true"]');
  await expect(missingRow).toContainText("Deleted task");
  await missingRow.getByRole("button", { name: "Unpin Deleted task" }).click();
  await expect(missingRow).toHaveCount(0);

  // Pin the open Agent task with the keyboard (p), verify single highlight when also in Needs you.
  await expect(page.getByRole("heading", { name: task.title })).toBeVisible();
  await page.keyboard.press("p");
  const pinRow = panel(page).locator(".work-pin-row", { hasText: task.title });
  await expect(pinRow).toBeVisible();
  await expect(pinRow.locator(".status-mark")).toHaveAttribute("data-status", "delivered");
  await expect(pinRow).toContainText("Needs you");
  await expect(pinRow.locator('a[aria-current="page"]')).toHaveCount(1);
  await expect(panel(page).locator('.work-record a[aria-current="page"]')).toHaveCount(0);

  // Reloading keeps the pin and reopens the task.
  await page.reload();
  await page.evaluate(() => {
    location.hash = "#claims";
  });
  await expect(pinRow).toBeVisible();
  await pinRow.locator("a.work-pin").click();
  await expect(page.getByRole("heading", { name: task.title })).toBeVisible();

  // Keyboard unpin removes the group.
  await page.keyboard.press("p");
  await expect(panel(page).locator(".work-pins")).toHaveCount(0);

  // Second project is isolated from project A's pins.
  await page.evaluate((ws) => {
    localStorage.setItem(
      `trellin.work.pinned.v2.${encodeURIComponent(ws)}`,
      JSON.stringify([{ kind: "task", id: "11111111-aaaa-4111-8111-111111111111", label: "Project A only" }]),
    );
  }, workspaceA);
  await page.goto("/#session=project-b");
  await page.evaluate(() => {
    location.hash = "#claims";
  });
  await expect(panel(page).locator(".work-pins")).toHaveCount(0);
});

test("the panel reads in Chinese", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
  await page.goto("/#session=fixture");
  await page.evaluate(() => {
    location.hash = "#claims";
  });
  await expect(panel(page).getByText("等你判断 · 2")).toBeVisible();
  await panel(page).getByRole("button", { name: "逐项处理" }).click();
  await expect(peek(page)).toContainText("第 1 项，共 2 项");
});

const LONG_LEAN =
  "theorem long_statement\n" +
  Array.from(
    { length: 14 },
    (_, i) => `  (h${i} : Fintype.card S ≤ m → ∃ C, C ∈ M ∧ dist (p C) (q C) ≥ 1 - m * (1 - k m))`,
  ).join("\n");

async function withLongLean(page: Page) {
  await page.route("**/api/graph?*", async (route) => {
    const response = await route.fetch();
    const graph = await response.json();
    for (const node of graph.nodes ?? []) if (node.kind === "goal") node.formalization = LONG_LEAN;
    await route.fulfill({ response, json: graph });
  });
}

test("a long Lean statement starts folded and stays contained when expanded or previewed", async ({ page }) => {
  await withLongLean(page);
  await openWork(page);
  await fixtureCard(page).click();
  const lean = reader(page)
    .locator("details")
    .filter({ has: page.locator(".code-block") });
  const code = lean.locator(".code-block");
  await expect(code).toContainText("h13");
  await expect(code).toBeHidden();
  await lean.locator("summary").click();
  await expect(code).toBeVisible();
  const codeBox = (await code.boundingBox())!;
  const now = (await reader(page).locator(".claim-reader-now").boundingBox())!;
  expect(codeBox.y + codeBox.height).toBeLessThanOrEqual(now.y);
  await page.keyboard.press("Escape");

  // Opening a claim from the list uses the side preview so the list stays stable and keeps Lean folded.
  await page.getByRole("button", { name: "Display", exact: true }).click();
  await page.getByRole("menuitemradio", { name: "List", exact: true }).click();
  const firstRow = page.locator(".work-display-list > li").first();
  const secondRow = page.locator(".work-display-list > li").nth(1);
  const secondTopBefore = (await secondRow.boundingBox())!.y;
  await firstRow.locator(".board-card-toggle").click();
  await expect(reader(page)).toBeVisible();
  const listLeanCode = reader(page).locator("details .code-block");
  await expect(listLeanCode).toBeHidden();
  await page.keyboard.press("Escape");
  await expect(secondRow).toBeVisible();
  expect((await secondRow.boundingBox())!.y).toBe(secondTopBefore);
});

test("panel sections fold and stay folded, and a record page's groups hang under its entry", async ({ page }) => {
  await openWork(page);
  const views = panel(page).getByRole("button", { name: "Views" });
  await expect(views).toHaveAttribute("aria-expanded", "true");
  await views.click();
  await expect(views).toHaveAttribute("aria-expanded", "false");
  await expect(panel(page).getByRole("link", { name: /^All claims/ })).toHaveCount(0);
  await page.reload();
  await expect(panel(page).getByRole("button", { name: "Views" })).toHaveAttribute("aria-expanded", "false");
  await panel(page).getByRole("button", { name: "Views" }).click();

  await panel(page)
    .getByRole("link", { name: /^Library/ })
    .click();
  const branch = panel(page).locator(".work-branch");
  await expect(branch.getByRole("link", { name: /^Everything/ })).toBeVisible();
  // The groups follow the Library entry, with the remaining records after them.
  const libraryBox = (await panel(page)
    .getByRole("link", { name: /^Library/ })
    .boundingBox())!;
  expect((await branch.boundingBox())!.y).toBeGreaterThan(libraryBox.y);
  const fold = panel(page).getByRole("button", { name: "Fold Library groups" });
  await fold.click();
  await expect(branch).toHaveCount(0);
  await panel(page).getByRole("button", { name: "Show Library groups" }).click();
  await expect(panel(page).locator(".work-branch")).toBeVisible();
});

for (const locale of [
  { code: "en", handle: "Handle", openPage: "Open page", needsYou: /Needs you · 2/ },
  { code: "zh-CN", handle: "处理", openPage: "打开页面", needsYou: /等你判断 · 2/ },
] as const) {
  for (const viewport of [
    { width: 640, height: 460 },
    { width: 1440, height: 900 },
  ]) {
    test(`waiting rows stay stationary when quick actions appear on hover or keyboard focus (${locale.code}, ${viewport.width}×${viewport.height}) (#586)`, async ({
      page,
    }) => {
      await page.setViewportSize(viewport);
      await page.route("**/api/inbox", async (route) => {
        const response = await route.fetch();
        const inbox = await response.json();
        if (inbox.items?.[0]) {
          inbox.items[0] = {
            ...inbox.items[0],
            claim_title:
              "Long waiting claim title that must remain legible in narrow work panels without shifting rows",
          };
        }
        await route.fulfill({ response, json: inbox });
      });

      await page.goto("/#session=fixture");
      if (locale.code === "zh-CN") {
        await page.evaluate(() => {
          location.hash = "#settings";
        });
        await page.getByRole("button", { name: "简体中文", exact: true }).click();
        await expect(page.locator("html")).toHaveAttribute("lang", "zh-CN");
      }
      await page.evaluate(() => {
        location.hash = "#claims";
      });

      await expect(panel(page).getByText(locale.needsYou)).toBeVisible();
      const first = waiting(page).nth(0);
      const second = waiting(page).nth(1);
      await expect(first).toBeVisible();
      await expect(second).toBeVisible();

      // Move pointer outside the list and measure the resting geometry of the second row.
      await page.mouse.move(viewport.width - 10, viewport.height - 10);
      const firstHandle = first.getByRole("button", { name: locale.handle, exact: true });
      const firstOpen = first.getByRole("link", { name: locale.openPage, exact: true });
      await expect(firstHandle).toBeHidden();
      const restingSecond = (await second.boundingBox())!;
      const navBox = (await panel(page).boundingBox())!;
      expect(restingSecond).not.toBeNull();

      // Hovering the first row shows both actions within the panel without moving the second row.
      await first.hover();
      await expect(firstHandle).toBeVisible();
      await expect(firstOpen).toBeVisible();
      const afterHover = (await second.boundingBox())!;
      expect(Math.abs(afterHover.y - restingSecond.y)).toBeLessThanOrEqual(0.5);
      for (const action of [firstHandle, firstOpen]) {
        const box = (await action.boundingBox())!;
        expect(box.x).toBeGreaterThanOrEqual(navBox.x - 1);
        expect(box.x + box.width).toBeLessThanOrEqual(navBox.x + navBox.width + 1);
        expect(box.y + box.height).toBeLessThanOrEqual(afterHover.y + 1);
      }

      // Move pointer away and test keyboard focus & tabbing through the first row's actions into the second row.
      await page.mouse.move(viewport.width - 10, viewport.height - 10);
      await expect(firstHandle).toBeHidden();
      const firstMain = first.locator(".waiting-main");
      const secondMain = second.locator(".waiting-main");
      await firstMain.focus();
      await expect(firstHandle).toBeVisible();
      expect(Math.abs((await second.boundingBox())!.y - restingSecond.y)).toBeLessThanOrEqual(0.5);

      await page.keyboard.press("Tab");
      await expect(firstHandle).toBeFocused();
      expect(Math.abs((await second.boundingBox())!.y - restingSecond.y)).toBeLessThanOrEqual(0.5);

      await page.keyboard.press("Tab");
      await expect(firstOpen).toBeFocused();
      expect(Math.abs((await second.boundingBox())!.y - restingSecond.y)).toBeLessThanOrEqual(0.5);

      await page.keyboard.press("Tab");
      await expect(secondMain).toBeFocused();
      await expect(firstHandle).toBeHidden();
      const secondHandle = second.getByRole("button", { name: locale.handle, exact: true });
      await expect(secondHandle).toBeVisible();
      expect(Math.abs((await second.boundingBox())!.y - restingSecond.y)).toBeLessThanOrEqual(0.5);

      // Clicking Handle on the second row opens the second item (not the first).
      const secondTitle = (await second.locator("strong").textContent())?.trim() ?? "";
      expect(secondTitle.length).toBeGreaterThan(0);
      await secondHandle.click();
      await expect(peek(page)).toBeVisible();
      await expect(peek(page)).toContainText("2");
      await expect(peek(page)).toContainText(secondTitle);
    });
  }
}
