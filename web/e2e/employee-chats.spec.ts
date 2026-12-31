import { expect, test, type Page } from "@playwright/test";
import type { Conversation, ConversationRequest } from "../src/api/conversations";
import type { ModelConnection } from "../src/api/modelConnections";
import type { TeamAgent } from "../src/api/teamAgents";

const connection: ModelConnection = {
  id: "9a33cb02-fa5c-40f4-bc2e-591c368e754e",
  provider: "codex-cli",
  model: "native-default",
  label: "Research Codex",
  status: "connected",
  fingerprint: "a".repeat(64),
};
const analyst: TeamAgent = {
  id: "a9a3cb02-fa5c-40f4-bc2e-591c368e754e",
  revision: 1,
  connection_id: connection.id,
  name: "Research Analyst",
  description: "Checks the assumptions",
  avatar: "compass",
  instructions: "Identify missing assumptions.",
  starters: [],
};
const reviewer: TeamAgent = {
  ...analyst,
  id: "b9a3cb02-fa5c-40f4-bc2e-591c368e754e",
  name: "Proof Reviewer",
  description: "Reviews the argument",
  avatar: "book",
  instructions: "Review the argument.",
};
const acceptedAt = "2026-11-20T02:00:00Z";

function task(
  id: string,
  title: string,
  agentId: string | null,
  status?: "running" | "answered" | "failed",
): Conversation {
  return {
    id,
    title,
    agent_id: agentId,
    claim_id: null,
    statement_id: null,
    node_id: null,
    created_at: acceptedAt,
    updated_at: acceptedAt,
    revision: status ? 1 : 0,
    running: status === "running",
    messages: [
      ...(status ? [{ id: id + "-turn", role: "user" as const, text: "Please take a look.", at: acceptedAt }] : []),
      ...(status === "answered"
        ? [{ id: id + "-reply", role: "assistant" as const, text: "The argument checks out.", at: acceptedAt }]
        : []),
    ],
    latest_error: status === "failed" ? "conversation.interrupted" : null,
    latest_turn: status
      ? {
          provider: connection.provider,
          requested_model: connection.model,
          model: null,
          preview: "Please take a look.",
          at: acceptedAt,
          status,
        }
      : null,
  };
}

async function openChats(page: Page, threads: Conversation[], loseFirstCreateResponse = false, chatsLabel = "Chats") {
  const creates: { agent_id: string; title: string; request_id: string }[] = [];
  const createdThreads = new Map<string, Conversation>();
  const previews: ConversationRequest[] = [];
  const sends: (ConversationRequest & { token: string; confirm_external: boolean })[] = [];
  await page.route("**/api/team-agents", (route) => route.fulfill({ json: { agents: [analyst, reviewer] } }));
  await page.route("**/api/model-connections", (route) => route.fulfill({ json: { connections: [connection] } }));
  await page.route("**/api/project-intake/models", (route) => route.fulfill({ json: { models: [] } }));
  await page.route(/\/api\/conversations(?:[/?]|$)/, (route) => {
    const request = route.request();
    const url = new URL(request.url());
    switch (url.pathname) {
      case "/api/conversations/thread": {
        const thread = threads.find(({ id }) => id === url.searchParams.get("thread_id"));
        return route.fulfill({ json: { thread: thread ? { ...thread, latest_turn: undefined } : undefined } });
      }
      case "/api/conversations/create": {
        const body = request.postDataJSON() as (typeof creates)[number];
        creates.push(body);
        const existing = createdThreads.get(body.request_id);
        if (existing) return route.fulfill({ json: { thread: existing } });
        const thread = task(crypto.randomUUID(), body.title, body.agent_id);
        createdThreads.set(body.request_id, thread);
        threads.unshift(thread);
        if (loseFirstCreateResponse && creates.length === 1) {
          return route.fulfill({ status: 503, json: { error: "unreadable_response" } });
        }
        return route.fulfill({ json: { thread } });
      }
      case "/api/conversations/preview":
        previews.push(request.postDataJSON());
        return route.fulfill({
          json: { token: "fixture-preview", provider: connection.provider, model: connection.model, external: true },
        });
      case "/api/conversations/send": {
        const body = request.postDataJSON() as (typeof sends)[number];
        sends.push(body);
        const thread = threads.find(({ id }) => id === body.thread_id);
        if (!thread) return route.fulfill({ status: 404, json: { error: "conversation.missing" } });
        thread.running = true;
        thread.revision += 1;
        thread.latest_error = null;
        thread.messages.push({ id: body.request_id, role: "user", text: body.text, at: acceptedAt });
        thread.latest_turn = {
          provider: connection.provider,
          requested_model: connection.model,
          model: null,
          preview: body.text,
          at: acceptedAt,
          status: "running",
        };
        return route.fulfill({ json: { thread } });
      }
      default:
        return route.fulfill({ json: { threads } });
    }
  });
  await page.goto("/#session=fixture");
  await page.getByRole("link", { name: chatsLabel, exact: true }).click();
  return { creates, createdThreads, previews, sends };
}

test("employee tasks and drafts stay separate when both employees use the same model connection", async ({ page }) => {
  const running = task("aa000000-0000-4000-8000-000000000001", "Check assumptions", analyst.id, "running");
  const failed = task("aa000000-0000-4000-8000-000000000002", "Test a counterexample", analyst.id, "failed");
  const proof = task("aa000000-0000-4000-8000-000000000003", "Review the proof", reviewer.id, "answered");
  Object.assign(proof.messages.at(-1)!, { provider: "codex-cli", model: "fixture-prover" });
  const legacy = {
    ...task("aa000000-0000-4000-8000-000000000004", "Earlier conversation", null, "answered"),
    claim_id: "11111111-1111-4111-8111-111111111111",
    node_id: "obligation:55555555-5555-4555-8555-555555555555:2",
  };
  await page.clock.install({ time: new Date("2026-11-20T02:00:02Z") });
  const { creates, previews, sends } = await openChats(page, [running, failed, proof, legacy]);
  const roster = page.getByRole("list", { name: "Agents" });
  const analystRow = roster.getByRole("link", { name: /Research Analyst/ });
  const reviewerRow = roster.getByRole("link", { name: /Proof Reviewer/ });
  const search = page.getByRole("searchbox", { name: "Search Agents" });
  await expect(roster.getByRole("link")).toHaveCount(2);
  await search.fill("review");
  await expect(reviewerRow).toBeVisible();
  await expect(analystRow).toHaveCount(0);
  await search.clear();
  await expect(analystRow).toContainText("1 chat reply running");
  await expect(reviewerRow).toContainText("No active chat replies");

  await analystRow.click();
  const switcher = page.getByRole("button", { name: /^Switch conversation:/ });
  const options = page.getByRole("listbox").getByRole("option");
  const runningOption = options.filter({ hasText: running.title });
  const failedOption = options.filter({ hasText: failed.title });
  const status = page.locator(".employee-chat-head .employee-chat-status");
  await expect(switcher).toHaveText(running.title);
  const heading = page.getByRole("heading", { name: analyst.name, exact: true });
  await expect(heading).toBeVisible();
  expect(await heading.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await switcher.press("Enter");
  await expect(options).toHaveCount(2);
  await expect(runningOption).toHaveAttribute("aria-selected", "true");
  await expect(runningOption).toContainText("Working");
  const taskSearch = page.getByRole("combobox", { name: "Search conversations" });
  await expect(taskSearch).toBeFocused();
  await expect(taskSearch).toHaveAttribute("aria-activedescendant", (await runningOption.getAttribute("id")) ?? "");
  await expect(failedOption).toContainText("Send failed");
  await taskSearch.press("ArrowDown");
  await expect(taskSearch).toHaveAttribute("aria-activedescendant", (await failedOption.getAttribute("id")) ?? "");
  await taskSearch.press("Escape");
  await expect(options).toHaveCount(0);
  await expect(switcher).toBeFocused();
  await expect(status).toHaveText("1 chat reply running · 1 reply failed");
  const activity = page.locator(".chat-feed").getByRole("status");
  await expect(activity).toHaveCount(1);
  await expect(activity).toContainText("Waiting for Research Analyst to reply");
  const feed = page.locator(".chats-main .chat-feed");
  await expect(feed.locator(".chat-send-status .team-agent-avatar")).toHaveAttribute("data-avatar", "compass");
  await expect(feed.locator('[data-from="you"] .team-agent-avatar')).toHaveCount(0);
  await expect(page.locator(".chat-send-elapsed")).toHaveText(/^\d+ sec$/);

  await switcher.press("ArrowUp");
  await expect(taskSearch).toBeFocused();
  await taskSearch.press("ArrowDown");
  await taskSearch.press("Enter");
  await expect(switcher).toHaveText(failed.title);
  await expect(switcher).toBeFocused();
  const analystDraft = page.getByRole("textbox", { name: "Message Research Analyst" });
  await analystDraft.fill("Compare the boundary cases.");
  await reviewerRow.click();
  await expect(switcher).toHaveText(proof.title);
  await switcher.click();
  await expect(options).toHaveCount(1);
  await expect(options.first()).toHaveText(proof.title);
  await expect(options.first()).toHaveAttribute("aria-selected", "true");
  await page.getByRole("combobox", { name: "Search conversations" }).press("Enter");
  await expect(switcher).toBeFocused();
  await expect(status).toHaveText("No active chat replies");
  const reply = feed.locator('[data-from="model"]');
  const avatar = reply.locator(".team-agent-avatar");
  await expect(avatar).toHaveAttribute("data-avatar", "book");
  await expect(avatar).toHaveAttribute("aria-hidden", "true");
  await expect(reply.locator(".speaker")).toContainText(reviewer.name);
  await expect(reply.locator(".speaker")).toContainText("fixture-prover");
  const reviewerDraft = page.getByRole("textbox", { name: "Message Proof Reviewer" });
  await expect(reviewerDraft).toHaveValue("");
  await reviewerDraft.fill("Check the use of induction.");
  await analystRow.click();
  await expect(switcher).toHaveText(failed.title);
  await expect(analystDraft).toHaveValue("Compare the boundary cases.");
  await switcher.click();
  await runningOption.click();
  await expect(analystDraft).toHaveValue("");

  expect([creates.length, previews.length, sends.length]).toEqual([0, 0, 0]);
  running.running = false;
  running.latest_turn!.status = "answered";
  running.messages.push({
    id: "first-reply",
    role: "assistant",
    text: "The assumptions are explicit.",
    at: acceptedAt,
  });
  await page.clock.fastForward(8100);
  await expect(status).toHaveText("No active chat replies · 1 reply failed");
  await expect(page.getByText("The assumptions are explicit.", { exact: true })).toBeVisible();
  await expect(activity).toHaveCount(0);
  await expect(avatar).toHaveAttribute("data-avatar", "compass");
  await expect(reply.locator(".speaker")).toContainText(analyst.name);
  await expect(page.locator(".chat-send-elapsed")).toHaveCount(0);

  await switcher.click();
  await failedOption.click();
  await expect(analystDraft).toHaveValue("Compare the boundary cases.");
  await expect(page.getByRole("button", { name: "Send message", exact: true })).toBeEnabled();
  await analystDraft.press("Enter");
  await expect(activity).toContainText("Waiting for Research Analyst to reply");
  expect(previews).toHaveLength(1);
  expect(previews[0]).toEqual({
    thread_id: failed.id,
    connection_id: connection.id,
    text: "Compare the boundary cases.",
    request_id: expect.any(String),
  });
  expect(sends).toEqual([{ ...previews[0], token: "fixture-preview", confirm_external: true }]);
  expect(creates).toHaveLength(0);

  await reviewerRow.click();
  await expect(reviewerDraft).toHaveValue("Check the use of induction.");
  await expect(status).toHaveText("No active chat replies");
  const chatNav = page.getByRole("navigation", { name: "Chats", exact: true });
  await expect(chatNav.getByRole("link", { name: /Earlier conversation|Proof obligation 2/ })).toHaveCount(0);
  await expect(chatNav.getByRole("button", { name: "New conversation", exact: true })).toHaveCount(0);
  await chatNav.getByRole("link", { name: "Conversation history" }).click();
  await expect(page.getByRole("heading", { name: "Conversation history" })).toBeVisible();
  await page.getByRole("link", { name: /Earlier conversation/ }).click();
  await expect(page.getByRole("heading", { name: legacy.title })).toBeVisible();
  await expect(page.getByText("The argument checks out.", { exact: true })).toBeVisible();
  await expect(feed.locator(".team-agent-avatar")).toHaveCount(0);
  await expect(reply.locator(".speaker")).not.toContainText(reviewer.name);
  await expect(page.getByText("Linked to a proof node", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Conversation model" })).toBeVisible();
  await chatNav.getByRole("link", { name: "Conversation history" }).click();
  await page.getByRole("link", { name: /Proof obligation 2/ }).click();
  await expect(page.getByRole("heading", { name: "Proof obligation 2" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Open in Project map" })).toBeVisible();

  await analystRow.click();
  await switcher.click();
  await runningOption.click();
  await page.reload();
  await expect(switcher).toHaveText(running.title);
  await expect(analystDraft).toBeVisible();
  await expect(avatar).toHaveAttribute("data-avatar", "compass");
  await expect(page.getByText("The assumptions are explicit.", { exact: true })).toBeVisible();
  expect(sends).toHaveLength(1);
});

test("creating a task binds it to the selected employee and retries the same request", async ({ page }) => {
  const { creates, createdThreads, previews, sends } = await openChats(page, [], true);
  const roster = page.getByRole("list", { name: "Agents" });
  await roster.getByRole("link", { name: /Proof Reviewer/ }).click();
  await expect(page.getByRole("heading", { name: "Proof Reviewer", exact: true })).toBeVisible();
  expect(creates).toHaveLength(0);

  await page.getByRole("button", { name: "New conversation", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "New conversation" });
  const name = dialog.getByRole("textbox", { name: "Conversation title" });
  const submit = dialog.getByRole("button", { name: "Create conversation" });
  await name.fill("Prove the base case");
  await submit.click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  await expect(name).toHaveValue("Prove the base case");
  expect(creates).toEqual([{ title: "Prove the base case", agent_id: reviewer.id, request_id: expect.any(String) }]);
  await submit.click();
  await expect(dialog).toBeHidden();
  const selected = page.getByRole("button", { name: /^Switch conversation:/ });
  await expect(selected).toHaveText("Prove the base case");
  expect(creates).toEqual([creates[0], creates[0]]);
  await expect(page).toHaveURL(new RegExp(createdThreads.get(creates[0]!.request_id)!.id + "$"));
  await selected.click();
  const options = page.getByRole("listbox").getByRole("option");
  await expect(options).toHaveCount(1);
  await expect(options.first()).toHaveAttribute("aria-selected", "true");
  await page.getByRole("combobox", { name: "Search conversations" }).press("Escape");
  await expect(page.getByRole("textbox", { name: "Message Proof Reviewer" })).toBeVisible();
  expect(previews).toHaveLength(0);
  expect(sends).toHaveLength(0);
  await roster.getByRole("link", { name: /Research Analyst/ }).click();
  await expect(page.getByRole("heading", { name: "Research Analyst", exact: true })).toBeVisible();
  await expect(selected).toHaveCount(0);
});

test("the task picker and legacy history are reachable in a narrow window", async ({ page }) => {
  await page.setViewportSize({ width: 640, height: 460 });
  const longTitle = "Check every assumption that would be needed to make the comparison hold across all cases";
  const assigned = task("aa000000-0000-4000-8000-000000000005", longTitle, analyst.id, "running");
  const legacy = task("aa000000-0000-4000-8000-000000000006", "Unbound research chat", null, "answered");
  const { creates, previews, sends } = await openChats(page, [assigned, legacy]);
  // #328: Chats opens on the latest Agent conversation, even where the list and the chat cannot sit side by side.
  const picker = page.getByRole("button", { name: "Switch conversation: " + longTitle });
  await expect(picker).toBeVisible();
  const heading = page.getByRole("heading", { name: analyst.name, exact: true });
  expect(await heading.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
  await picker.click();
  const entry = page.getByRole("option", { name: new RegExp(longTitle) });
  await expect(entry).toBeInViewport({ ratio: 1 });
  await expect(entry).toHaveAttribute("aria-selected", "true");
  await page.getByRole("combobox", { name: "Search conversations" }).press("Escape");
  const newTask = page.getByRole("button", { name: "New conversation", exact: true });
  await expect(newTask).toBeInViewport({ ratio: 1 });
  await expect(page.locator(".direct-composer")).toBeInViewport({ ratio: 1 });
  await picker.click();
  await newTask.click();
  const dialog = page.getByRole("dialog", { name: "New conversation" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await page.getByRole("link", { name: "Back to chats" }).click();
  await page.getByRole("link", { name: "Conversation history" }).click();
  await expect(page.getByRole("heading", { name: "Conversation history" })).toBeVisible();
  await page.getByRole("link", { name: /Unbound research chat/ }).click();
  await page.reload();
  await expect(page.getByRole("heading", { name: legacy.title })).toBeVisible();
  await expect(page.getByText("The argument checks out.", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Conversation history" }).click();
  await page.getByRole("link", { name: "Back to chats" }).click();
  await expect(page.getByRole("list", { name: "Agents" })).toBeVisible();
  expect([creates.length, previews.length, sends.length]).toEqual([0, 0, 0]);
});

test("Chats uses the same Agent name in Chinese and searches saved profiles", async ({ page }) => {
  await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
  await openChats(page, [], false, "对话");
  const roster = page.getByRole("list", { name: "Agent", exact: true });
  await expect(roster.getByRole("link")).toHaveCount(2);
  await page.getByRole("searchbox", { name: "搜索 Agent", exact: true }).fill("review");
  await expect(roster.getByRole("link")).toHaveCount(1);
  await expect(roster.getByRole("link")).toContainText(reviewer.name);
});

for (const locale of [
  {
    code: "en",
    chats: "Chats",
    agents: "Agents",
    newConversation: "New conversation",
    dialogHint: "Starts a new conversation only. Assign work separately in Agent tasks.",
    quietChat: "No active chat replies",
    chatOnly: "1 chat reply running",
    assignmentOnly: "No active chat replies · 1 assignment active",
    bothActive: "1 chat reply running · 1 assignment active",
    assignmentsUnavailable: "No active chat replies · Assignments unavailable",
    chatsUnavailable: "Chat status unavailable · 1 assignment active",
    messageAnalyst: "Message Research Analyst",
  },
  {
    code: "zh-CN",
    chats: "对话",
    agents: "Agent",
    newConversation: "新建对话",
    dialogHint: "仅新建对话，不会分派作业；如需分派作业，请前往「Agent 任务」。",
    quietChat: "无进行中对话回复",
    chatOnly: "1 条对话回复中",
    assignmentOnly: "无进行中对话回复 · 1 项作业进行中",
    bothActive: "1 条对话回复中 · 1 项作业进行中",
    assignmentsUnavailable: "无进行中对话回复 · 作业状态不可用",
    chatsUnavailable: "对话状态不可用 · 1 项作业进行中",
    messageAnalyst: "给 Research Analyst 发消息",
  },
] as const) {
  test(`Chats distinguishes chat replies from active assignments and unavailable status (${locale.code}) (#587)`, async ({
    page,
  }) => {
    if (locale.code === "zh-CN") {
      await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
    }
    const quietThread = task("aa000000-0000-4000-8000-000000000011", "Boundary check", analyst.id, "answered");
    const chatOnlyThread = task("aa000000-0000-4000-8000-000000000012", "Active reply", reviewer.id, "running");
    const workDispatches: string[] = [];
    let workMode: "active" | "unavailable" = "active";

    await page.route(/\/api\/agent-work(?:\/.*|\?.*)?$/, (route) => {
      if (route.request().method() !== "GET") {
        workDispatches.push(route.request().url());
        return route.fulfill({ status: 500, json: { error: "unexpected" } });
      }
      if (workMode === "unavailable") {
        return route.fulfill({ status: 503, json: { error: "unavailable" } });
      }
      return route.fulfill({
        json: {
          available: true,
          tasks: [
            {
              id: "cc000000-0000-4000-8000-000000000001",
              title: "Verify lemma",
              agent_id: analyst.id,
              agent_name: analyst.name,
              mode: "draft",
              status: "running",
              created_at: acceptedAt,
              updated_at: acceptedAt,
              delivery_sha256: null,
              predecessor_id: null,
              error: null,
            },
          ],
        },
      });
    });

    const { creates, previews, sends } = await openChats(page, [quietThread, chatOnlyThread], false, locale.chats);
    const roster = page.getByRole("list", { name: locale.agents, exact: true });
    const analystRow = roster.getByRole("link", { name: /Research Analyst/ });
    const reviewerRow = roster.getByRole("link", { name: /Proof Reviewer/ });
    const headerStatus = page.locator(".employee-chat-head .employee-chat-status");

    // Assignment only (analyst) vs chat reply only (reviewer).
    await expect(analystRow).toContainText(locale.assignmentOnly);
    await expect(reviewerRow).toContainText(locale.chatOnly);
    await expect(reviewerRow).not.toContainText(locale.assignmentOnly);

    // Opening and switching conversations does not dispatch work or send messages.
    await analystRow.click();
    await expect(headerStatus).toHaveText(locale.assignmentOnly);
    await reviewerRow.click();
    await expect(headerStatus).toHaveText(locale.chatOnly);
    await analystRow.click();
    expect([creates.length, previews.length, sends.length, workDispatches.length]).toEqual([0, 0, 0, 0]);

    // New conversation dialog clearly states it starts a conversation only.
    await page.getByRole("button", { name: locale.newConversation, exact: true }).click();
    const dialog = page.getByRole("dialog", { name: locale.newConversation });
    await expect(dialog).toContainText(locale.dialogHint);
    await dialog.getByRole("button").first().click();
    await expect(dialog).toBeHidden();

    // Starting a chat reply while the assignment remains active shows simultaneous activity.
    const draft = page.getByRole("textbox", { name: locale.messageAnalyst });
    await draft.fill("Share the intermediate bound.");
    await draft.press("Enter");
    await expect(headerStatus).toHaveText(locale.bothActive);
    await expect(analystRow).toContainText(locale.bothActive);
    expect(sends).toHaveLength(1);
    expect(workDispatches).toHaveLength(0);

    // Unavailable assignments status is surfaced explicitly instead of claiming global idleness.
    workMode = "unavailable";
    quietThread.running = false;
    quietThread.latest_turn!.status = "answered";
    await page.reload();
    await expect(analystRow).toContainText(locale.assignmentsUnavailable);
    await expect(headerStatus).toHaveText(locale.assignmentsUnavailable);

    // Unavailable chat status still preserves visible active assignments.
    workMode = "active";
    await page.unroute(/\/api\/conversations(?:[/?]|$)/);
    await page.route(/\/api\/conversations(?:[/?]|$)/, (route) =>
      route.fulfill({ status: 503, json: { error: "conversation.unavailable" } }),
    );
    await page.reload();
    await expect(analystRow).toContainText(locale.chatsUnavailable);
  });
}

test("multiple sub-agents on a task stay identifiable across task switches, transitions, reload, and Team Chat handoff (#106)", async ({
  page,
}) => {
  const primary: Conversation = {
    ...task("aa000000-0000-4000-8000-000000000021", "Verify stability reduction", analyst.id, "running"),
    activity_state: "running",
    live_events: [
      { id: "ev-1", stage: "starting", message: "Accepted by workbench", at: acceptedAt },
      { id: "ev-2", stage: "waiting", message: "Waiting for codex-cli", at: acceptedAt },
    ],
    child_activities: [
      {
        id: "child-1",
        thread_id: "aa000000-0000-4000-8000-000000000021",
        agent_id: analyst.id,
        agent_name: analyst.name,
        assigned_work: "Check boundary lemma case A",
        status: "running",
        latest_event: "Running tactic check",
        events: [],
        started_at: acceptedAt,
        updated_at: acceptedAt,
      },
      {
        id: "child-2",
        thread_id: "aa000000-0000-4000-8000-000000000021",
        agent_id: analyst.id,
        agent_name: analyst.name,
        assigned_work: "Search counterexample for case B",
        status: "blocked",
        latest_event: "Needs premise confirmation",
        events: [],
        started_at: acceptedAt,
        updated_at: acceptedAt,
      },
    ],
  };
  const queued = {
    ...task("aa000000-0000-4000-8000-000000000022", "Follow-up bound check", analyst.id),
    activity_state: "queued" as const,
  };
  const noEventsRunning = task("aa000000-0000-4000-8000-000000000023", "Silent runtime check", reviewer.id, "running");

  await page.clock.install({ time: new Date("2026-11-20T02:00:05Z") });
  const { sends } = await openChats(page, [primary, queued, noEventsRunning]);

  // Employee status summary counts running + queued tasks and omits zero counts.
  const headerStatus = page.locator(".employee-chat-head .employee-chat-status");
  await expect(headerStatus).toHaveText("1 chat reply running · 1 queued");

  // Expandable activity distinguishes two sub-agents sharing one Agent profile by assigned work.
  const drawer = page.locator(".conversation-activity-panel");
  await expect(drawer.locator("summary")).toContainText("2 sub-agents · 1 running · 1 blocked");
  await drawer.locator("summary").click();
  await expect(drawer.getByText("Check boundary lemma case A", { exact: true })).toBeVisible();
  await expect(drawer.getByText("Search counterexample for case B", { exact: true })).toBeVisible();
  await expect(drawer.getByText("Running tactic check", { exact: true })).toBeVisible();

  // Switch to the queued task, keep a draft, switch back without submitting any message.
  const switcher = page.getByRole("button", { name: /^Switch conversation:/ });
  await switcher.click();
  await page.getByRole("option", { name: /Follow-up bound check/ }).click();
  const draft = page.getByRole("textbox", { name: `Message ${analyst.name}` });
  await draft.fill("Draft note for queued task");
  await switcher.click();
  await page.getByRole("option", { name: /Verify stability reduction/ }).click();
  expect(sends).toHaveLength(0);

  // Record a sub-agent transition and verify reload preserves updated child state and summary.
  primary.child_activities![0]!.status = "completed";
  primary.child_activities![0]!.latest_event = "Base case proved";
  primary.running = false;
  primary.activity_state = "blocked";
  primary.latest_turn!.status = "answered";
  await page.reload();
  await expect(headerStatus).toHaveText("1 queued · 1 blocked");
  const reloadedDrawer = page.locator(".conversation-activity-panel");
  await reloadedDrawer.locator("summary").click();
  await expect(reloadedDrawer.getByText("Base case proved", { exact: true })).toBeVisible();

  // Runtime with no intermediate events still shows last confirmed state and elapsed time.
  const roster = page.getByRole("list", { name: "Agents" });
  await roster.getByRole("link", { name: /Proof Reviewer/ }).click();
  await expect(page.locator(".chat-send-status [role='status']")).toHaveText(`Waiting for ${reviewer.name} to reply`);
  await expect(page.locator(".chat-send-elapsed")).toBeVisible();

  // Team -> Agents row provides a direct Chat handoff back to this employee.
  await page.locator("nav.rail").getByRole("link", { name: /^Team/ }).click();
  await page.locator(".section-nav").getByRole("link", { name: "Agents", exact: true }).click();
  const chatAction = page.getByRole("link", { name: `Chat with ${analyst.name}`, exact: true });
  await expect(chatAction).toHaveAttribute("href", "#chat/" + encodeURIComponent("employee/" + analyst.id));
  await chatAction.click();
  await expect(page.getByRole("heading", { name: analyst.name, exact: true })).toBeVisible();
});
