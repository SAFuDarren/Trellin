// SPDX-License-Identifier: Apache-2.0
import { expect, test, type Locator } from "@playwright/test";
import type { Conversation, ConversationSummary } from "../src/api/conversations";
import type { ModelConnection } from "../src/api/modelConnections";
import type { TeamAgent } from "../src/api/teamAgents";
import { openDestination, railSpace } from "./navigation";
import { FIXTURE_CLAIM_TITLE, mapClaim } from "./project-map";

const CONNECTION: ModelConnection = {
  id: "9a33cb02-fa5c-40f4-bc2e-591c368e754e",
  provider: "codex-cli",
  model: "native-default",
  label: "Research Codex",
  status: "connected",
  fingerprint: "a".repeat(64),
};

const AGENT: TeamAgent = {
  id: "a9a3cb02-fa5c-40f4-bc2e-591c368e754e",
  revision: 1,
  connection_id: CONNECTION.id,
  name: "Research Analyst",
  description: "Checks the assumptions",
  avatar: "compass",
  instructions: "Identify missing assumptions.",
  starters: [],
};

const SENT_AT = "2026-11-20T11:40:00Z";
const SUMMARY: ConversationSummary = {
  id: "aaa00000-0000-4000-8000-000000000001",
  agent_id: AGENT.id,
  title: "Check the proof scope",
  claim_id: null,
  statement_id: null,
  node_id: null,
  created_at: SENT_AT,
  updated_at: SENT_AT,
  running: false,
  revision: 1,
};

const THREAD: Conversation = {
  ...SUMMARY,
  messages: [
    { id: "fixture-request", role: "user", text: "Which assumptions does this argument use?", at: SENT_AT },
    {
      id: "fixture-reply",
      role: "assistant",
      text: "The argument uses only the confirmed assumptions.",
      at: SENT_AT,
    },
  ],
};

function createGate() {
  let release!: () => void;
  const promise = new Promise<void>((resolve) => {
    release = resolve;
  });
  return { promise, release };
}

async function expectLoadingAndSlow(region: Locator) {
  await expect(region).toBeVisible();
  await expect(region).toHaveAttribute("aria-busy", "true");
  expect(await region.locator(".loading-block").count()).toBeGreaterThanOrEqual(2);
  const statuses = region.locator('[role="status"]');
  await expect(statuses).toHaveCount(1);
  // Wait for slow threshold (~1800ms) and confirm a single visible reassurance appears.
  const slowNote = region.locator(".loading-slow-note");
  await expect(slowNote).toBeVisible({ timeout: 5000 });
  await expect(slowNote).toHaveText("Still working…");
  await expect(statuses).toHaveCount(1);
}

test.beforeEach(async ({ request }) => {
  await request.post("/__reset", { data: {} });
});

test.afterEach(async ({ page }) => {
  await page.unrouteAll({ behavior: "ignoreErrors" });
});

test("inspector reserves layout with placeholders, shows slow status, respects reduced motion, and retries on error", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const gate = createGate();
  let mode: "delay" | "fail" | "ok" = "delay";

  await page.route("**/api/graph?*", async (route) => {
    if (mode === "delay") {
      await gate.promise;
      await route.continue();
      return;
    }
    if (mode === "fail") {
      await route.fulfill({ status: 503, json: { error: "unavailable" } });
      return;
    }
    await route.continue();
  });

  await page.goto("/#session=fixture");
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeVisible();
  await mapClaim(page, FIXTURE_CLAIM_TITLE).click();

  const inspector = page.locator("#review");
  const loading = inspector.locator('[data-loading-region="true"]');
  await expectLoadingAndSlow(loading);

  // Reduced motion disables placeholder animation.
  const animState = await loading
    .locator(".loading-block")
    .first()
    .evaluate((el) => {
      const style = getComputedStyle(el);
      return { name: style.animationName, duration: style.animationDuration };
    });
  expect(animState.name === "none" || animState.duration === "0s").toBe(true);

  const detailBefore = await page.locator("#node-detail").boundingBox();
  expect(detailBefore).not.toBeNull();
  expect(detailBefore!.height).toBeGreaterThan(180);

  mode = "ok";
  gate.release();
  await expect(inspector.getByRole("heading", { name: FIXTURE_CLAIM_TITLE, exact: true })).toBeVisible();
  await expect(loading).toHaveCount(0);

  const detailAfter = await page.locator("#node-detail").boundingBox();
  expect(detailAfter).not.toBeNull();
  expect(Math.abs(detailAfter!.x - detailBefore!.x)).toBeLessThanOrEqual(2);
  expect(Math.abs(detailAfter!.width - detailBefore!.width)).toBeLessThanOrEqual(2);

  // Now fail a fresh claim load and recover via Retry.
  mode = "fail";
  await mapClaim(page, "单射映射的复合").click();
  const errorBox = inspector.locator('[data-load-error="true"]');
  await expect(errorBox).toBeVisible();
  await expect(errorBox.getByRole("alert")).toBeVisible();
  const retry = errorBox.getByRole("button", { name: "Retry" });
  await expect(retry).toBeVisible();

  mode = "ok";
  await retry.click();
  await expect(errorBox).toHaveCount(0);
  await expect(inspector.getByRole("heading", { name: "Other claim", exact: true })).toBeVisible();
});

test("Proof task dialog shows layout-stable placeholders while delayed and recovers via Retry", async ({ page }) => {
  const gate = createGate();
  let mode: "delay" | "fail" | "ok" = "delay";

  await page.route("**/api/proof-task?*", async (route) => {
    if (mode === "delay") {
      await gate.promise;
      await route.continue();
      return;
    }
    if (mode === "fail") {
      await route.fulfill({ status: 503, json: { error: "unavailable" } });
      return;
    }
    await route.continue();
  });

  await page.goto("/#session=fixture");
  await mapClaim(page, "单射映射的复合").click();
  const inspector = page.locator("#review");
  await expect(inspector.getByRole("heading", { name: "Other claim", exact: true })).toBeVisible();

  await inspector.getByRole("button", { name: "Proof task" }).click();
  const dialog = page.locator("dialog.project-entry[open]");
  await expect(dialog).toBeVisible();

  const loading = dialog.locator('[data-loading-region="true"]');
  await expectLoadingAndSlow(loading);

  const boxBefore = await dialog.boundingBox();
  expect(boxBefore).not.toBeNull();
  expect(boxBefore!.height).toBeGreaterThan(320);

  mode = "ok";
  gate.release();
  await expect(loading).toHaveCount(0);
  await expect(dialog.getByRole("heading", { name: "单射映射的复合" })).toBeVisible();

  const boxAfter = await dialog.boundingBox();
  expect(boxAfter).not.toBeNull();
  expect(Math.abs(boxAfter!.width - boxBefore!.width)).toBeLessThanOrEqual(2);

  // Close and reopen against a failing response, then Retry.
  await dialog.getByRole("button", { name: "Close" }).click();
  await expect(dialog).toHaveCount(0);

  mode = "fail";
  await mapClaim(page, "连续自然数之积的奇偶性").click();
  await expect(inspector.getByRole("heading", { name: "Other claim", exact: true })).toBeVisible();
  await inspector.getByRole("button", { name: "Proof task" }).click();
  const errorBox = dialog.locator('[data-load-error="true"]');
  await expect(errorBox).toBeVisible();
  await expect(errorBox.getByRole("alert")).toBeVisible();

  mode = "ok";
  await errorBox.getByRole("button", { name: "Retry" }).click();
  await expect(errorBox).toHaveCount(0);
  await expect(dialog.getByRole("heading", { name: "连续自然数之积的奇偶性" })).toBeVisible();
});

test("Library table reserves split table and inspector width while loading and recovers via Retry", async ({
  page,
}) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const gate = createGate();
  let mode: "delay" | "fail" | "ok" = "delay";

  await page.route("**/api/library", async (route) => {
    if (mode === "delay") {
      await gate.promise;
      await route.continue();
      return;
    }
    if (mode === "fail") {
      await route.fulfill({ status: 503, json: { error: "unavailable" } });
      return;
    }
    await route.continue();
  });

  await page.goto("/#session=fixture");
  await openDestination(page, "Library");

  const libraryPage = page.locator(".library-page");
  const loading = libraryPage.locator('[data-loading-region="true"]');
  await expectLoadingAndSlow(loading);

  const primaryBefore = await libraryPage.locator(".primary").boundingBox();
  const asideBefore = await libraryPage.locator(".aside").boundingBox();
  expect(primaryBefore).not.toBeNull();
  expect(asideBefore).not.toBeNull();

  mode = "ok";
  gate.release();
  await expect(page.getByRole("row", { name: /Nat\.add_zero/ })).toBeVisible();
  await expect(loading).toHaveCount(0);

  const primaryAfter = await libraryPage.locator(".primary").boundingBox();
  expect(primaryAfter).not.toBeNull();
  // Primary column width stays stable because the aside space was reserved while loading.
  expect(Math.abs(primaryAfter!.width - primaryBefore!.width)).toBeLessThanOrEqual(4);

  // Navigate to a fresh failed Library load and recover via Retry.
  mode = "fail";
  await page.goto("/#session=fixture");
  await openDestination(page, "Library");
  const errorBox = libraryPage.locator('[data-load-error="true"]');
  await expect(errorBox).toBeVisible();
  await expect(errorBox.getByRole("alert")).toBeVisible();

  mode = "ok";
  await errorBox.getByRole("button", { name: "Retry" }).click();
  await expect(errorBox).toHaveCount(0);
  await expect(page.getByRole("row", { name: /Nat\.add_zero/ })).toBeVisible();
});

test("Claims board shows layout-stable placeholders while delayed and retries on failure", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const gate = createGate();
  let mode: "delay" | "fail" | "ok" = "delay";

  await page.route("**/api/claims", async (route) => {
    if (mode === "delay") {
      await gate.promise;
      await route.continue();
      return;
    }
    if (mode === "fail") {
      await route.fulfill({ status: 503, json: { error: "unavailable" } });
      return;
    }
    await route.continue();
  });

  await page.goto("/#session=fixture");
  await openDestination(page, "Claims");

  const main = page.locator("main.section-main");
  const loading = main.locator('[data-loading-region="true"]');
  await expectLoadingAndSlow(loading);

  const boxBefore = await loading.boundingBox();
  expect(boxBefore).not.toBeNull();
  expect(boxBefore!.height).toBeGreaterThan(240);

  mode = "ok";
  gate.release();
  await expect(main.getByText(FIXTURE_CLAIM_TITLE, { exact: true }).first()).toBeVisible();
  await expect(loading).toHaveCount(0);

  // Reload Claims against a failing response and recover via Retry.
  mode = "fail";
  await page.goto("/#session=fixture");
  await openDestination(page, "Claims");
  const errorBox = main.locator('[data-load-error="true"]');
  await expect(errorBox).toBeVisible();
  await expect(errorBox.getByRole("alert")).toBeVisible();

  mode = "ok";
  await errorBox.getByRole("button", { name: "Retry" }).click();
  await expect(errorBox).toHaveCount(0);
  await expect(main.getByText(FIXTURE_CLAIM_TITLE, { exact: true }).first()).toBeVisible();
});

test("Conversation thread anchors composer without jump while loading and retries on error", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  const gate = createGate();
  let mode: "delay" | "fail" | "ok" = "delay";

  await page.route("**/api/team-agents", (route) => route.fulfill({ json: { agents: [AGENT] } }));
  await page.route("**/api/model-connections", (route) => route.fulfill({ json: { connections: [CONNECTION] } }));
  await page.route("**/api/project-intake/models", (route) => route.fulfill({ json: { models: [] } }));
  await page.route("**/api/conversations", (route) => route.fulfill({ json: { threads: [SUMMARY] } }));
  await page.route("**/api/conversations/thread?*", async (route) => {
    if (mode === "delay") {
      await gate.promise;
      await route.fulfill({ json: { thread: THREAD } });
      return;
    }
    if (mode === "fail") {
      await route.fulfill({ status: 503, json: { error: "unavailable" } });
      return;
    }
    await route.fulfill({ json: { thread: THREAD } });
  });

  await page.goto("/#session=fixture");
  await railSpace(page, "Chats").click();

  const panel = page.locator(".chats-main .conversation-panel");
  const loading = panel.locator('[data-loading-region="true"]');
  await expectLoadingAndSlow(loading);

  const composerBefore = await panel.locator(".direct-composer").boundingBox();
  expect(composerBefore).not.toBeNull();

  mode = "ok";
  gate.release();
  await expect(panel.locator(".chat-feed").getByText(THREAD.messages[1]!.text)).toBeVisible();
  await expect(loading).toHaveCount(0);

  const composerAfter = await panel.locator(".direct-composer").boundingBox();
  expect(composerAfter).not.toBeNull();
  // Composer stays pinned at the bottom without jumping when messages arrive.
  expect(Math.abs(composerAfter!.y - composerBefore!.y)).toBeLessThanOrEqual(2);

  // Fresh visit with failing thread fetch shows Retry and recovers cleanly.
  mode = "fail";
  await page.goto("/#session=fixture");
  await railSpace(page, "Chats").click();
  const errorBox = panel.locator('[data-load-error="true"]');
  await expect(errorBox).toBeVisible();
  await expect(errorBox.getByRole("alert")).toBeVisible();
  const composerOnError = await panel.locator(".direct-composer").boundingBox();
  expect(composerOnError).not.toBeNull();
  expect(Math.abs(composerOnError!.y - composerAfter!.y)).toBeLessThanOrEqual(2);

  mode = "ok";
  await errorBox.getByRole("button", { name: "Retry" }).click();
  await expect(errorBox).toHaveCount(0);
  await expect(panel.locator(".chat-feed").getByText(THREAD.messages[1]!.text)).toBeVisible();
});
