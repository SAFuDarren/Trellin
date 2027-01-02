import { expect, test, type Page } from "@playwright/test";
import type { ProjectClaim } from "../src/api/projectCanvas";
import type { Atlas, GraphSnapshot } from "../src/workbench/types";
import { FIXTURE_CLAIM_TITLE } from "./project-map";

// #346: the primary fixture has a pending review, running jobs and a blocker on obligation 2.
const CLAIM = "11111111-1111-4111-8111-111111111111";
const OBLIGATION = "obligation:55555555-5555-4555-8555-555555555555:2";
const card = (page: Page) => page.locator(".lane-card-toggle").filter({ hasText: FIXTURE_CLAIM_TITLE });

async function openReader(page: Page) {
  await page.goto("/#session=fixture");
  await page.evaluate(() => (location.hash = "claims"));
  await card(page).click();
  const reader = page.locator(".claim-reader");
  await expect(reader.locator(".claim-reader-title")).toHaveText(FIXTURE_CLAIM_TITLE);
  return reader;
}

async function expectObligation(page: Page) {
  const node = page.locator(".main-proof-graph").getByRole("button", { name: /^Proof obligation 2/ });
  await expect(node).toHaveAttribute("aria-pressed", "true");
  await expect(node).toHaveAttribute("data-node", OBLIGATION);
}

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "wait" });
});

test("the claim list resizes with pointer and keyboard, remembers its width and resets on double-click", async ({
  page,
}) => {
  const reader = await openReader(page);
  const list = reader.locator(".claim-reader-list");
  const edge = reader.getByRole("separator", { name: "Resize claim list" });
  const width = async (size: number) => {
    await expect(edge).toHaveAttribute("aria-valuenow", String(size));
    await expect.poll(async () => Math.round((await list.boundingBox())!.width)).toBe(size);
  };
  await expect(edge).toHaveAttribute("aria-valuemin", "240");
  await expect(edge).toHaveAttribute("aria-valuemax", "440");
  await width(300);
  const box = (await edge.boundingBox())!;
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 80, y, { steps: 4 });
  await page.mouse.up();
  await width(380);
  await edge.press("ArrowRight");
  await width(396);
  await edge.press("Shift+ArrowRight");
  await width(440);
  await page.reload();
  await card(page).click();
  await width(440);
  for (let i = 0; i < 5; ++i) await edge.press("Shift+ArrowLeft");
  await width(240);
  await edge.dblclick();
  await width(300);
});

for (const locale of ["en", "zh-CN"] as const) {
  const zh = locale === "zh-CN";
  test(`activity and blockers in ${locale} keep research text and put scheduling codes in the original record`, async ({
    page,
  }) => {
    await page.addInitScript((value) => localStorage.setItem("research-multiplier-language", value), locale);
    await configureClaim(page, "blocked");
    await page.route("**/api/graph?*", async (route) => {
      const response = await route.fetch();
      const graph: GraphSnapshot = await response.json();
      graph.focus_id = OBLIGATION;
      graph.blockers = [{ node_id: OBLIGATION, kind: "budget_exhausted", reason: "budget_exhausted" }];
      await route.fulfill({ response, json: graph });
    });
    const feedback = "Apply Nat.add_zero after rewriting the premise.";
    const reason = "Check the second premise first.";
    const activity = [
      { kind: "worker", state: "running", text: "Lean advancement has an active worker." },
      { kind: "model", state: "running", text: "Model proposal leased to a worker." },
      { kind: "task", state: "future_state", text: "Research task (other job) future state." },
      { kind: "pass", state: "budget_exhausted", text: `Lean advancement recorded: budget exhausted. ${reason}` },
      { kind: "agent_feedback", state: "recorded", text: feedback },
    ].map((item, index) => ({ ...item, id: String(index), node_id: OBLIGATION }));
    await page.route("**/api/activity?*", (route) => route.fulfill({ json: { claim_id: CLAIM, activity } }));
    const reader = await openReader(page);
    const recent = reader.locator(".claim-reader-activity");
    const budget = zh ? "预算用完" : "Budget used up";
    await expect(recent).toContainText(feedback);
    await expect(recent).toContainText(reason);
    await expect(recent).toContainText(budget);
    await expect(recent).toContainText(zh ? "状态暂不可用" : "Status unavailable");
    await expect(recent).not.toContainText(
      /worker|Lean advancement|Model proposal|Research task|future_state|budget_exhausted/,
    );
    const now = reader.locator(".claim-reader-now");
    await expect(now).toContainText(budget);
    await now.getByRole("button").click();
    const inspector = page.locator("#node-detail");
    await expect(inspector.locator(".detail-note")).toContainText(budget);
    const raw = inspector.getByText("budget_exhausted", { exact: true });
    await expect(raw).toBeHidden();
    await inspector.getByText(zh ? "原始记录" : "Original record", { exact: true }).click();
    await expect(raw).toBeVisible();
  });

  test(`the ${locale} reading area keeps its actions and stacks the columns in a compact window`, async ({ page }) => {
    await page.addInitScript((value) => localStorage.setItem("research-multiplier-language", value), locale);
    await page.emulateMedia({ colorScheme: zh ? "dark" : "light" });
    await page.setViewportSize({ width: 1680, height: 960 });
    const reader = await openReader(page);
    const main = reader.locator(".claim-reader-main");
    const side = reader.locator(".claim-reader-side");
    await expect(main.locator("p.math").first()).toHaveText("∀ n, n = 0 + n");
    await expect(main.locator(".claim-reader-now")).toContainText(zh ? "当前" : "Now");
    await expect(main.getByRole("region", { name: zh ? "待证义务" : "Proof obligations" })).toBeVisible();
    await expect(side.getByRole("region", { name: zh ? "最近活动" : "Recent activity" })).toBeVisible();
    const actions = zh
      ? ["看板", "询问 Agent", "新建证明任务", "证明画布"]
      : ["Board", "Ask an Agent", "New proof task", "Proof canvas"];
    for (const name of actions) await expect(reader.getByRole("button", { name, exact: true })).toBeEnabled();
    const right = async () => {
      const box = (await main.boundingBox())!;
      return box.x + box.width;
    };
    await expect.poll(async () => (await side.boundingBox())!.x - (await right())).toBeGreaterThanOrEqual(0);
    await page.setViewportSize({ width: 640, height: 460 });
    await expect
      .poll(async () => {
        const box = (await main.boundingBox())!;
        return (await side.boundingBox())!.y - (box.y + box.height);
      })
      .toBeGreaterThanOrEqual(0);
    expect(await reader.evaluate((element) => element.scrollWidth - element.clientWidth)).toBeLessThanOrEqual(1);
    await reader.getByRole("button", { name: zh ? "看板" : "Board", exact: true }).click();
    await expect(card(page)).toBeVisible();
  });
}

// Strip higher-priority work one level at a time so a lower priority cannot hide a pending review or run.
async function configureClaim(page: Page, state: "review" | "running" | "blocked" | "ready" | "unavailable") {
  if (state === "review") return;
  await page.route("**/api/inbox", (route) => route.fulfill({ json: { items: [] } }));
  if (state === "running") return;
  await page.route("**/api/team", async (route) => {
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), jobs: [] } });
  });
  await page.route("**/api/activity?*", (route) => route.fulfill({ json: { claim_id: CLAIM, activity: [] } }));
  if (state === "blocked") return;
  await page.route("**/api/atlas", async (route) => {
    const response = await route.fetch();
    const atlas: Atlas = await response.json();
    const claim = atlas.claims.find((entry) => entry.id === CLAIM)!;
    claim.blocked = 0;
    claim.awaiting_review = 0;
    await route.fulfill({ response, json: atlas });
  });
  await page.route("**/api/graph?*", async (route) => {
    const response = await route.fetch();
    const graph: GraphSnapshot = await response.json();
    await route.fulfill({ response, json: { ...graph, blockers: [] } });
  });
  await page.route("**/api/project-canvas/claims", async (route) => {
    const response = await route.fetch();
    const index: { claims: ProjectClaim[] } = await response.json();
    // No unmet dependencies, even if the detailed proof-task read fails.
    index.claims.find((entry) => entry.id === CLAIM)!.uses = [];
    await route.fulfill({ response, json: index });
  });
  await page.route("**/api/proof-task?*", async (route) => {
    if (state === "unavailable") return route.fulfill({ status: 503, json: { error: "unreadable_response" } });
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        state: "ready",
        blocker: null,
        can_start: true,
        scope: { token: "fixture-proof-scope", proposition: "∀ n : Nat, n = 0 + n", basis: [], omitted_basis: 0 },
      },
    });
  });
}

for (const [state, action, label] of [
  ["review", "Review result", "Waiting for your review"],
  ["running", "View run", "Proof task running"],
  ["blocked", "View blocker", "无法从已确认的前提推出 ∀ n, n + 0 = n"],
  ["ready", "Start proof task", "Ready to start"],
] as const) {
  test(`Now offers one next action and opens its target: ${action}`, async ({ page }) => {
    await configureClaim(page, state);
    const reader = await openReader(page);
    const now = reader.getByRole("region", { name: "Now", exact: true });
    await expect(now).toContainText(label);
    const next = now.getByRole("button");
    await expect(next).toHaveCount(1);
    await expect(next).toHaveAccessibleName(action);
    await next.click();
    if (state === "review") {
      const floating = page.locator(".work-peek-float");
      await expect(floating).toContainText("reverseZeroAdd");
      await expect(floating.getByRole("button", { name: "Approve and next" })).toBeVisible();
    } else if (state === "ready") {
      const task = page.getByRole("dialog", { name: "Proof task", exact: true });
      await expect(task.getByRole("heading", { name: FIXTURE_CLAIM_TITLE })).toBeVisible();
      await expect(task.getByRole("button", { name: "Authorize and start" })).toBeDisabled();
    } else {
      await expectObligation(page);
    }
  });
}

test("a failed task lookup never offers to start work based on dependencies alone", async ({ page }) => {
  await configureClaim(page, "unavailable");
  const failed = page.waitForResponse(
    (response) => response.url().endsWith(`/api/proof-task?claim=${CLAIM}`) && response.status() === 503,
  );
  const reader = await openReader(page);
  await failed;
  const now = reader.getByRole("region", { name: "Now", exact: true });
  await expect(now.getByRole("button")).toHaveAccessibleName("Inspect proof");
  await expect(now).not.toContainText("Ready to start");
});

test("Ask an Agent carries the selected claim into chat", async ({ page }) => {
  const reader = await openReader(page);
  await reader.getByRole("button", { name: "Ask an Agent", exact: true }).click();
  const chat = page.getByRole("region", { name: "Agent chat", exact: true });
  await expect(chat.getByText(`Context · ${FIXTURE_CLAIM_TITLE}`, { exact: true })).toBeVisible();
});

test("New proof task opens the dialog for the current claim", async ({ page }) => {
  const reader = await openReader(page);
  await reader.getByRole("button", { name: "New proof task", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Proof task", exact: true });
  await expect(dialog.getByRole("heading", { name: FIXTURE_CLAIM_TITLE })).toBeVisible();
});

test("Proof canvas opens the current claim", async ({ page }) => {
  const reader = await openReader(page);
  await reader.getByRole("button", { name: "Proof canvas", exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`#workbench/claim/${CLAIM}(?:/|$)`));
  await expect(page.locator(".main-proof-graph")).toBeVisible();
});

test("an obligation opens the corresponding step in the proof", async ({ page }) => {
  const reader = await openReader(page);
  const rows = reader.getByRole("region", { name: "Proof obligations" }).getByRole("button");
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("Verified");
  await expect(rows.last()).toContainText("In progress");
  await rows.last().click();
  await expectObligation(page);
});

for (const stale of [false, true]) {
  test(`recent activity opens the ${stale ? "fallback" : "original"} proof node`, async ({ page }) => {
    const text = "Rechecked the second obligation";
    await page.route("**/api/activity?*", (route) =>
      route.fulfill({
        json: {
          claim_id: CLAIM,
          activity: [
            {
              id: "job:2",
              kind: "agent_feedback",
              state: "recorded",
              node_id: stale ? "obligation:removed" : OBLIGATION,
              fallback_node_id: stale ? OBLIGATION : `goal:${CLAIM}`,
              text,
              at: "2026-11-10T10:00:00Z",
            },
          ],
        },
      }),
    );
    const reader = await openReader(page);
    const activity = reader.getByRole("region", { name: "Recent activity" });
    await expect(reader.locator(".claim-reader-statement > p.math")).toBeVisible();
    await expect(activity).toContainText(text);
    await activity.getByRole("button").click();
    await expectObligation(page);
  });
}

test("the focused failure takes precedence over an earlier open obligation", async ({ page }) => {
  await configureClaim(page, "blocked");
  await page.route("**/api/graph?*", async (route) => {
    const response = await route.fetch();
    const graph: GraphSnapshot = await response.json();
    graph.focus_id = OBLIGATION;
    graph.blockers = [
      { node_id: OBLIGATION.replace(/:2$/, ":1"), kind: "open_obligation", reason: "First unresolved formula" },
      { node_id: "goal:" + CLAIM, kind: "blocked", reason: "Search blocked" },
      { node_id: OBLIGATION, kind: "blocked", reason: "Proof failed at step two" },
    ];
    await route.fulfill({ response, json: graph });
  });
  const reader = await openReader(page);
  const now = reader.locator(".claim-reader-now");
  await expect(now).toContainText("Proof failed at step two");
  await now.getByRole("button", { name: "View blocker" }).click();
  await expectObligation(page);
});

test("obligations discharged into lemma links retain the recorded progress", async ({ page }) => {
  await page.route("**/api/project-canvas/claims", async (route) => {
    const response = await route.fetch();
    const index: { claims: ProjectClaim[] } = await response.json();
    index.claims.find((entry) => entry.id === CLAIM)!.obligations = { verified: 2, total: 2 };
    await route.fulfill({ response, json: index });
  });
  await page.route("**/api/graph?*", async (route) => {
    const response = await route.fetch();
    const graph: GraphSnapshot = await response.json();
    graph.nodes = graph.nodes.filter((node) => node.kind !== "obligation");
    await route.fulfill({ response, json: graph });
  });
  const reader = await openReader(page);
  const obligations = reader.getByRole("region", { name: "Proof obligations" });
  await expect(reader.locator(".claim-reader-list [aria-current=true]")).toContainText("2/2");
  await expect(obligations).toContainText("2 of 2 obligations verified");
  await expect(obligations.getByRole("button")).toHaveCount(0);
  await expect(obligations).not.toContainText("No recorded obligations");
});
