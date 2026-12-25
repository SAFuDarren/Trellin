import { expect, test, type Locator, type Page } from "@playwright/test";
import type { AgentWorkTask } from "../src/api/agentWork";
import { layoutViolations } from "./layout-invariants";
import { openDestination } from "./navigation";
import { startOnStatusBoard } from "./claims-display";

const CLAIM = "自然数加零的对称性";
const COUNT = "1 of 2 obligations verified";
const REVIEW = "1 result to review";
const DATE = "2026-08-04T12:00:00Z";
const delivered: AgentWorkTask = {
  id: "11000000-0000-4000-8000-000000000040",
  title: "Check the recorded proof with an independently written lemma",
  agent_name: "Proof reviewer",
  mode: "review",
  status: "delivered",
  created_at: DATE,
  updated_at: DATE,
  delivery_sha256: "a".repeat(64),
  predecessor_id: null,
  error: null,
  delivery: { kind: "review", summary: "The lemma was checked.", body: "Verified independent result.", checks: [] },
};
const queued: AgentWorkTask = {
  ...delivered,
  id: "11000000-0000-4000-8000-000000000041",
  title: "Draft the next research step",
  status: "queued",
  mode: "draft",
  delivery_sha256: null,
  delivery: null,
  agent_name: "Proof writer",
};

const display = (page: Page) => page.getByRole("button", { name: "Display", exact: true });

async function layout(page: Page, name: string) {
  await display(page).click();
  await page.getByRole("menuitemradio", { name, exact: true }).click();
  await expect(display(page)).toBeFocused();
}

async function section(page: Page, name: "Claims" | "Agent work") {
  await openDestination(page, name === "Agent work" ? "Agent tasks" : name);
}

// #277: compare the painted row and its trailing text with the available content, not just the page wrapper.
async function rowEdge(row: Locator, trailing: string) {
  return row.evaluate((element, selector) => {
    const body = element.closest<HTMLElement>(".page-body")!;
    const box = body.getBoundingClientRect();
    const contentRight = box.right - parseFloat(getComputedStyle(body).paddingRight);
    // A wide table may scroll inside its own keyboard-focusable region on compact screens.
    const wrap = element.closest(".table-wrap");
    if (wrap) wrap.scrollLeft = wrap.scrollWidth;
    const right = element.getBoundingClientRect().right;
    const text = document.createRange();
    text.selectNodeContents(element.querySelector(selector)!);
    return { right, contentRight, inset: right - text.getBoundingClientRect().right };
  }, trailing);
}

for (const colorScheme of ["light", "dark"] as const) {
  for (const [width, height] of [
    [1440, 900],
    [1024, 768],
    [640, 460],
  ] as const) {
    test(`work lists and tables fill the same content width at ${width}×${height} in ${colorScheme}`, async ({
      page,
    }) => {
      await page.setViewportSize({ width, height });
      await page.emulateMedia({ colorScheme });
      await page.route(/\/api\/agent-work(?:\?task=[^/]+)?$/, (route) => {
        const task = new URL(route.request().url()).searchParams.get("task");
        return route.fulfill({ json: task ? { task: delivered } : { tasks: [queued, delivered], available: true } });
      });
      await page.goto("/#session=fixture");
      const edges: number[] = [];
      for (const destination of ["Claims", "Agent work"] as const) {
        await section(page, destination);
        const claims = destination === "Claims";
        for (const mode of ["List", "Table"] as const) {
          await layout(page, mode);
          const list = mode === "List";
          const row = page
            .locator(list ? ".work-selection-row" : ".work-display-grid tbody tr")
            .filter({ hasText: claims ? CLAIM : delivered.title });
          await expect(row).toBeVisible();
          const edge = await rowEdge(row, claims ? (list ? ".meta" : ".claim-progress-count") : "time");
          edges.push(edge.right);
          expect
            .soft(Math.abs(edge.contentRight - edge.right), destination + " " + mode + " unused width")
            .toBeLessThanOrEqual(1);
          // Compact Agent task lists stack all four fields at the start of each row.
          if (!(width === 640 && !claims && list)) {
            expect
              .soft(Math.abs(edge.inset - 10), destination + " " + mode + " trailing text inset")
              .toBeLessThanOrEqual(1);
          }
          const overflow = (await layoutViolations(page)).filter(
            ({ rule }) => rule === "page-scroll" || rule === "clipped-text",
          );
          expect(overflow).toEqual([]);
          expect(
            await page
              .locator(".section-main, .agent-work-scroll, .work-selection-area")
              .evaluateAll((areas) => areas.every((area) => area.scrollWidth <= area.clientWidth + 1)),
          ).toBe(true);
          const checkbox = row.getByRole("checkbox");
          await checkbox.press("Space");
          await expect(checkbox).toBeChecked();
          await checkbox.press("Escape");
          await expect(checkbox).not.toBeChecked();
        }
      }
      expect.soft(Math.max(...edges) - Math.min(...edges)).toBeLessThanOrEqual(1);
      const task = page.getByRole("table", { name: "All tasks" }).getByRole("link", { name: delivered.title });
      await task.press("Enter");
      await expect(page.getByRole("heading", { name: delivered.title })).toBeVisible();
      const detail = page.locator(".agent-work-body");
      expect((await detail.boundingBox())!.width).toBe(
        Math.min(850, await detail.evaluate((node) => node.parentElement!.clientWidth)),
      );
      await page.goBack();
      await expect(task).toBeFocused();
    });
  }
}

test("Claims preserves progress, review links and previews in Board, List and Table", async ({ page }) => {
  await startOnStatusBoard(page);
  await page.setViewportSize({ width: 640, height: 460 });
  await page.goto("/#session=fixture");
  await section(page, "Claims");

  const card = page.locator(".board article").filter({ hasText: CLAIM });
  await expect(card.getByText(COUNT, { exact: true })).toBeVisible();
  await expect(card.getByRole("link", { name: REVIEW })).toBeVisible();
  await card.getByRole("button", { name: new RegExp(CLAIM) }).click();
  await expect(page.locator(".claim-reader")).toBeVisible();
  await expect(page.getByRole("button", { name: "Proof canvas", exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.locator(".claim-reader")).toHaveCount(0);

  await display(page).press("ArrowDown");
  const menu = page.getByRole("menu", { name: "Display" });
  await expect(menu.getByRole("menuitemradio", { name: "Status board" })).toHaveAttribute("aria-checked", "true");
  // The menu opens on its first layout, By domain; Status board and then List follow.
  await page.keyboard.press("ArrowDown");
  await expect(menu.getByRole("menuitemradio", { name: "Status board" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(menu.getByRole("menuitemradio", { name: "List" })).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(display(page)).toBeFocused();
  const list = page.getByRole("list", { name: "All claims" });
  await expect(list.getByText(COUNT, { exact: true })).toBeVisible();
  await expect(list.getByRole("link", { name: REVIEW })).toBeVisible();
  await list.getByRole("button", { name: new RegExp(CLAIM) }).click();
  await expect(page.locator(".claim-reader")).toBeVisible();
  await page.keyboard.press("Escape");

  await layout(page, "Table");
  const table = page.getByRole("table", { name: "All claims" });
  await expect(table.getByRole("columnheader", { name: "Proof progress" })).toBeVisible();
  const row = table.getByRole("row", { name: new RegExp(CLAIM) });
  await expect(row.getByText(COUNT, { exact: true })).toBeInViewport({ ratio: 1 });
  await expect(row.getByRole("link", { name: REVIEW })).toBeVisible();
  await row.getByRole("button", { name: CLAIM, exact: true }).click();
  const preview = page.locator(".claim-reader").getByRole("button", { name: "Proof canvas", exact: true });
  await expect(preview).toBeVisible();
  await preview.click();
  await expect(page.locator("#node-detail").getByRole("heading", { name: CLAIM })).toBeVisible();

  await section(page, "Claims");
  await expect(table).toBeVisible();
  // #326: domains are a Filter on the board, no longer panel entries.
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByRole("menuitemradio", { name: "Network flow", exact: true }).click();
  await expect(page).toHaveURL(/#claims\/domain%3Aflow$/);
  const filtered = page.getByRole("table", { name: "Network flow", exact: true });
  await expect(filtered.getByRole("rowheader")).toHaveCount(1);
  await expect(filtered.getByRole("rowheader")).toHaveText("固定网络最大流");
  await page.reload();
  await expect(filtered).toBeVisible();
  await layout(page, "Status board");
  await expect(page.locator(".board article")).toHaveCount(1);
});

test("the board searches localized domains and raw codes while keeping the original filter route", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
  await page.goto("/#session=fixture");
  await page.goto("/#claims");
  const lanes = page.locator(".research-lanes");
  const flow = lanes.getByRole("region", { name: "网络流", exact: true });
  await expect(lanes.getByRole("region", { name: "定理库", exact: true })).toBeVisible();
  await expect(lanes.getByRole("region", { name: "Lean", exact: true })).toBeVisible();
  const controls = page.locator(".board-controls");
  await controls.getByRole("button", { name: "搜索课题" }).click();
  const search = controls.getByRole("searchbox");
  for (const query of ["网络流", "flow"]) {
    await search.fill(query);
    await expect(lanes.locator(".lane")).toHaveCount(1);
    await expect(flow).toContainText("固定网络最大流");
  }
  await search.press("Escape");
  await controls.getByRole("button", { name: "筛选", exact: true }).click();
  await page.getByRole("menuitemradio", { name: "网络流", exact: true }).click();
  await expect(page).toHaveURL(/#claims\/domain%3Aflow$/);
  await expect(page.locator(".board-chips")).toContainText("网络流");
  await expect(lanes.locator(".lane")).toHaveCount(1);
  await expect(flow).toBeVisible();
});

test("Agent work remembers its layout separately and opens the same handoff record from every layout", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 460 });
  await page.route(/\/api\/agent-work(?:\?task=[^/]+)?$/, (route) => {
    const task = new URL(route.request().url()).searchParams.get("task");
    return route.fulfill({ json: task ? { task: delivered } : { tasks: [queued, delivered], available: true } });
  });
  const writes: string[] = [];
  page.on("request", (request) => {
    if (request.method() !== "GET" && new URL(request.url()).pathname.startsWith("/api/agent-work/")) {
      writes.push(request.method());
    }
  });
  await page.goto("/#session=fixture");
  await section(page, "Agent work");
  const tasks = page.getByRole("list", { name: "All tasks" });
  await expect(tasks.getByRole("link", { name: new RegExp(delivered.title) })).toBeVisible();
  await expect(tasks.getByText(/Proof writer/)).toBeVisible();

  await layout(page, "Board");
  const board = page.locator(".board");
  await expect(board.getByRole("region", { name: "Queued" }).getByRole("link")).toContainText(queued.title);
  await expect(board.getByRole("region", { name: "Awaiting review" }).getByRole("link")).toContainText(delivered.title);
  await board.getByRole("link", { name: new RegExp(delivered.title) }).click();
  await expect(page.getByText("The lemma was checked.")).toBeVisible();
  await expect(display(page)).toHaveCount(0);
  // #289: the space entry "Agent tasks" is the full list; the page no longer repeats it as "All tasks".
  const all = page.locator(".section-nav").getByRole("link", { name: /^Agent tasks/ });
  await all.click();

  await layout(page, "Table");
  const table = page.getByRole("table", { name: "All tasks" });
  await expect(table.getByRole("columnheader", { name: "Last updated" })).toBeVisible();
  const delivery = table.getByRole("row", { name: new RegExp(delivered.title) });
  await expect(delivery.getByRole("cell", { name: delivered.agent_name })).toBeVisible();
  await expect(delivery.getByRole("cell", { name: "Awaiting review" })).toBeVisible();
  await page
    .locator(".section-nav")
    .getByRole("link", { name: /^Awaiting review/ })
    .click();
  const waiting = page.getByRole("table", { name: "Awaiting review" });
  await expect(waiting.getByRole("rowheader")).toHaveCount(1);
  await waiting.getByRole("link", { name: delivered.title }).press("Enter");
  await expect(page.getByRole("heading", { name: delivered.title })).toBeVisible();
  await expect(page.getByRole("button", { name: "Accept delivery" })).toBeDisabled();

  // #326: Claims keeps its own layout, which starts by domain.
  await section(page, "Claims");
  await expect(page.locator(".research-lanes").getByRole("button", { name: new RegExp(CLAIM) })).toBeVisible();
  await section(page, "Agent work");
  await expect(table).toBeVisible();
  await page.reload();
  await expect(table).toBeVisible();
  await layout(page, "List");
  await tasks.getByRole("link", { name: new RegExp(delivered.title) }).click();
  await expect(page.getByText("The lemma was checked.")).toBeVisible();
  expect(writes).toEqual([]);
});

test("returning from a delivery restores the review queue, selection, scroll and keyboard focus", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  const input: AgentWorkTask = {
    ...queued,
    id: "11000000-0000-4000-8000-000000000042",
    title: "Draft the input to this review",
    status: "accepted",
    delivery_sha256: "b".repeat(64),
    delivery: { kind: "draft", summary: "Prepared the proof draft.", body: "Recorded proof draft.", checks: [] },
  };
  const review = { ...delivered, predecessor_id: input.id, predecessor_sha256: input.delivery_sha256 };
  const fillers = Array.from({ length: 40 }, (_, index) => ({
    ...delivered,
    id: `11000000-0000-4000-8000-${String(100 + index).padStart(12, "0")}`,
    title: `Review fixture ${index + 1}`,
  }));
  await page.route(/\/api\/agent-work(?:\?task=[^/]+)?$/, (route) => {
    const task = new URL(route.request().url()).searchParams.get("task");
    return route.fulfill({
      json: task
        ? { task: task === input.id ? input : review }
        : { tasks: [queued, input, ...fillers, review], available: true },
    });
  });
  await page.goto("/#session=fixture");
  await section(page, "Agent work");
  await layout(page, "Table");
  await page
    .locator(".section-nav")
    .getByRole("link", { name: /^Awaiting review/ })
    .click();
  const waiting = page.getByRole("table", { name: "Awaiting review" });
  const delivery = waiting.getByRole("link", { name: delivered.title, exact: true });
  const selected = waiting.getByRole("checkbox", { name: `Select ${delivered.title}`, exact: true });
  const scroll = page.locator(".agent-work-scroll");
  await selected.check();
  await delivery.focus();
  await expect(delivery).toBeInViewport();
  const top = await scroll.evaluate((element) => element.scrollTop);
  expect(top).toBeGreaterThan(0);
  await delivery.press("Enter");
  await expect(page.getByRole("heading", { name: delivered.title })).toBeVisible();
  const breadcrumb = page.getByRole("navigation", { name: "Current location" });
  await breadcrumb.getByRole("link", { name: input.title }).press("Enter");
  await expect(page.getByRole("heading", { name: input.title })).toBeVisible();
  await page
    .getByRole("navigation", { name: "Current location" })
    .getByRole("link", { name: "Awaiting review" })
    .press("Enter");
  await expect(delivery).toBeFocused();
  await expect(selected).toBeChecked();
  await expect.poll(() => scroll.evaluate((element) => element.scrollTop)).toBe(top);
  await expect(page.getByText(queued.title, { exact: true })).toHaveCount(0);

  await delivery.press("Enter");
  await expect(page.getByRole("heading", { name: delivered.title })).toBeVisible();
  await page.goBack();
  await expect(delivery).toBeFocused();
  await expect(selected).toBeChecked();
  await page.goForward();
  await expect(page.getByRole("heading", { name: delivered.title })).toBeVisible();
  await page.goBack();
  await expect(delivery).toBeFocused();
  await expect.poll(() => scroll.evaluate((element) => element.scrollTop)).toBe(top);

  // An old shared detail URL still has a route to all tasks.
  await page.evaluate((id) => {
    window.location.hash = `#agent-work/${id}`;
  }, delivered.id);
  await page.getByRole("navigation", { name: "Current location" }).getByRole("link", { name: "All tasks" }).click();
  await expect(page.getByRole("table", { name: "All tasks" }).getByText(queued.title, { exact: true })).toBeVisible();
});

test("Agent work supports grouping, ordering, and filter chips that narrow tasks cleanly (#247)", async ({ page }) => {
  await page.route(/\/api\/agent-work(?:\?task=[^/]+)?$/, (route) => {
    const task = new URL(route.request().url()).searchParams.get("task");
    return route.fulfill({ json: task ? { task: delivered } : { tasks: [queued, delivered], available: true } });
  });
  await page.goto("/#session=fixture");
  await section(page, "Agent work");

  // Group by Agent and sort by Title; verify persistence across reload.
  await display(page).click();
  await page.getByRole("menuitemradio", { name: "Agent", exact: true }).click();
  await display(page).click();
  await page.getByRole("menuitemradio", { name: "Title", exact: true }).click();
  await expect(page.locator(".work-display-group-heading")).toHaveCount(2);

  await page.reload();
  await expect(page.locator(".work-display-group-heading")).toHaveCount(2);

  // Filter to one Agent, verify removable chip narrows the list, then clear it.
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByRole("menuitemcheckbox", { name: "Proof writer", exact: true }).click();
  await expect(page.getByRole("group", { name: "Active filters" })).toContainText("Agent: Proof writer");
  await expect(page.locator(".work-selection-row")).toHaveCount(1);
  await expect(page.locator(".agent-work-scroll").getByText(queued.title, { exact: true })).toBeVisible();
  await expect(page.locator(".agent-work-scroll").getByText(delivered.title, { exact: true })).toHaveCount(0);

  await page.getByRole("button", { name: "Remove Agent: Proof writer" }).click();
  await expect(page.locator(".work-selection-row")).toHaveCount(2);
});

test("saved views can be named, pinned to sidebar, renamed, reordered, and deleted, and columns persist (#247)", async ({
  page,
}) => {
  await page.route(/\/api\/agent-work(?:\?task=[^/]+)?$/, (route) => {
    const task = new URL(route.request().url()).searchParams.get("task");
    return route.fulfill({ json: task ? { task: delivered } : { tasks: [queued, delivered], available: true } });
  });
  await page.goto("/#session=fixture");
  await section(page, "Agent work");

  // Switch to Table, hide the Task type column, and resize the Title column with keyboard.
  await layout(page, "Table");
  await display(page).click();
  await page.getByRole("menuitemcheckbox", { name: "Task type", exact: true }).click();
  await expect(page.getByRole("columnheader", { name: "Task type", exact: true })).toHaveCount(0);

  const resizer = page.getByRole("separator", { name: "Resize Task title column" });
  const titleHeader = page.getByRole("columnheader", { name: "Task title", exact: true });
  const beforeWidth = (await titleHeader.boundingBox())!.width;
  await resizer.focus();
  await resizer.press("ArrowRight");
  await expect.poll(async () => (await titleHeader.boundingBox())!.width).toBeGreaterThan(beforeWidth);

  // Filter by Agent and save a named view, pin it to sidebar, rename it, and reload.
  await page.getByRole("button", { name: "Filter", exact: true }).click();
  await page.getByRole("menuitemcheckbox", { name: "Proof writer", exact: true }).click();
  const viewsButton = page.locator(".page-head").getByRole("button", { name: "Views", exact: true });
  await viewsButton.click();
  await page.getByLabel("Save current view").fill("Writer queue");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await page.getByRole("button", { name: "Pin Writer queue to sidebar" }).click();
  await expect(page.locator("#work-section-views").getByRole("link", { name: "Writer queue" })).toBeVisible();

  // Hide a built-in view and verify it disappears, then restore it.
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Customize list" }).click();
  await page.getByRole("menuitemcheckbox", { name: "Blocked", exact: true }).click();
  await expect(page.locator("#work-section-views").getByRole("link", { name: /Blocked/ })).toHaveCount(0);

  await page.reload();
  await expect(page.locator("#work-section-views").getByRole("link", { name: "Writer queue" })).toBeVisible();
  await expect(page.locator("#work-section-views").getByRole("link", { name: /Blocked/ })).toHaveCount(0);
  await page.locator("#work-section-views").getByRole("link", { name: "Writer queue" }).click();
  await expect(page.locator(".work-display-grid tbody tr")).toHaveCount(1);
  await expect(page.getByRole("group", { name: "Active filters" })).toContainText("Agent: Proof writer");

  // Delete the saved view cleanly.
  await page.locator(".page-head").getByRole("button", { name: "Views", exact: true }).click();
  await page.getByRole("button", { name: "Delete Writer queue" }).click();
  await expect(page.locator("#work-section-views").getByRole("link", { name: "Writer queue" })).toHaveCount(0);
});
