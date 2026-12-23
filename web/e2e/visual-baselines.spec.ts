// SPDX-License-Identifier: Apache-2.0
import { expect, test, type Page } from "@playwright/test";
import type { Conversation, ConversationSummary } from "../src/api/conversations";
import type { ModelConnection } from "../src/api/modelConnections";
import type { TeamAgent } from "../src/api/teamAgents";
import { openDestination, railSpace } from "./navigation";
import { FIXTURE_CLAIM_TITLE, mapClaim, openProof } from "./project-map";

const SIZES = [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 640, height: 460 },
] as const;

const connection: ModelConnection = {
  id: "9a33cb02-fa5c-40f4-bc2e-591c368e754e",
  provider: "codex-cli",
  model: "native-default",
  label: "Research Codex",
  status: "connected",
  fingerprint: "a".repeat(64),
};

const agent: TeamAgent = {
  id: "a9a3cb02-fa5c-40f4-bc2e-591c368e754e",
  revision: 1,
  connection_id: connection.id,
  name: "Research Analyst",
  description: "Checks the assumptions",
  avatar: "compass",
  instructions: "Identify missing assumptions.",
  starters: [],
};
const sentAt = "2026-11-20T11:40:00Z";
const summary: ConversationSummary = {
  id: "aaa00000-0000-4000-8000-000000000001",
  agent_id: agent.id,
  title: "Check the proof scope",
  claim_id: null,
  statement_id: null,
  node_id: null,
  created_at: sentAt,
  updated_at: sentAt,
  running: false,
  revision: 1,
};
const reply = "The argument uses only the confirmed assumptions.";
const thread: Conversation = {
  ...summary,
  messages: [
    { id: "fixture-request", role: "user", text: "Which assumptions does this argument use?", at: sentAt },
    { id: "fixture-reply", role: "assistant", text: reply, at: sentAt },
  ],
};

async function mockAgentChat(page: Page) {
  await page.route("**/api/team-agents", (route) => route.fulfill({ json: { agents: [agent] } }));
  await page.route("**/api/model-connections", (route) => route.fulfill({ json: { connections: [connection] } }));
  await page.route("**/api/project-intake/models", (route) => route.fulfill({ json: { models: [] } }));
  await page.route("**/api/conversations", (route) => route.fulfill({ json: { threads: [summary] } }));
  await page.route("**/api/conversations/thread?*", (route) => route.fulfill({ json: { thread } }));
}

async function readyProof(page: Page) {
  await openProof(page);
  const proof = page.locator(".main-proof-graph");
  await expect(proof.locator(".graph-node")).toHaveCount(7);
  await expect(proof.locator('.work[data-state="running"]')).toHaveText("2");
  return proof;
}

const SCREENS: Record<string, (page: Page) => Promise<void>> = {
  gallery: async (page) => {
    await page.evaluate(() => {
      location.hash = "#gallery";
    });
    await expect(page.getByRole("heading", { level: 1, name: "UI primitives" })).toBeVisible();
  },
  "project-map": async (page) => {
    await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeVisible();
    await expect(page.locator(".project-canvas-plot .project-canvas-node")).toHaveCount(5);
  },
  "proof-graph": async (page) => {
    await readyProof(page);
    const inspector = page.locator("#review");
    await inspector.getByRole("button", { name: "Collapse review column" }).click();
    await expect(inspector).toBeHidden();
  },
  "claim-inspector": async (page) => {
    await mapClaim(page, FIXTURE_CLAIM_TITLE).click();
    const inspector = page.locator("#review");
    await expect(inspector).toBeVisible();
    await expect(inspector.getByRole("heading", { name: FIXTURE_CLAIM_TITLE, exact: true })).toBeVisible();
  },
  "node-inspector": async (page) => {
    const proof = await readyProof(page);
    await proof.getByRole("button", { name: "Fit to window" }).click();
    const evidence = proof.getByRole("button", { name: /^reverseZeroAdd,/ });
    await evidence.click();
    await expect(evidence).toHaveAttribute("aria-pressed", "true");
    await expect(page.locator("#node-detail").getByRole("heading", { name: "reverseZeroAdd" })).toBeVisible();
  },
  review: async (page) => {
    await openDestination(page, "Review");
    await expect(page.locator(".decision-records-list > li")).toHaveCount(2);
  },
  claims: async (page) => {
    await openDestination(page, "Claims");
    await expect(page.locator("main").getByText(FIXTURE_CLAIM_TITLE, { exact: true }).first()).toBeVisible();
  },
  library: async (page) => {
    await openDestination(page, "Library");
    await expect(page.getByRole("row", { name: /Nat.add_zero/ })).toBeVisible();
  },
  "agent-chat": async (page) => {
    await railSpace(page, "Chats").click();
    await expect(page.locator(".chats-main .chat-feed").getByText(reply)).toBeVisible();
    await expect(page.locator(".chats-main .direct-composer")).toBeVisible();
  },
  "activity-drawer": async (page) => {
    await page.getByRole("button", { name: /^Agent activity/ }).click();
    await expect(page.getByRole("region", { name: "Agent activity", exact: true })).toBeVisible();
  },
};

for (const colorScheme of ["light", "dark"] as const) {
  for (const viewport of SIZES) {
    const variant = `${viewport.width}x${viewport.height}-${colorScheme}`;
    test.describe(variant, () => {
      test.use({ viewport, colorScheme });

      for (const [name, open] of Object.entries(SCREENS)) {
        test(name, async ({ page, request }) => {
          await expect(await request.post("/__reset", { data: {} })).toBeOK();
          // Freeze wall time while leaving timers and requestAnimationFrame available for camera fitting.
          await page.clock.setFixedTime(new Date("2026-11-20T12:00:00Z"));
          if (name === "agent-chat") await mockAgentChat(page);
          await page.goto("/#session=fixture");
          await open(page);
          await page.mouse.move(8, 8);
          await page.waitForLoadState("networkidle");
          await page.evaluate(async () => {
            await document.fonts.ready;
            await new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve)));
          });
          await expect(page).toHaveScreenshot(`${name}-${variant}.png`);
        });
      }
    });
  }
}
