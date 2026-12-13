import { expect, test } from "@playwright/test";
import type { AgentWorkSummary } from "../src/api/agentWork";
import type { Conversation, ConversationAnchor, ConversationRequest } from "../src/api/conversations";
import type { TeamAgent } from "../src/api/teamAgents";
import { FIXTURE_CLAIM_TITLE, mapClaim, openProof } from "./project-map";

const connection = {
  id: "shared-codex",
  provider: "codex-cli",
  model: "native-default",
  label: "Fixture Codex",
  status: "connected",
  fingerprint: "a".repeat(64),
};

test("Agent chat keeps map context explicit and preserves the selected Agent and draft across pages", async ({
  page,
  request,
}) => {
  await request.post("/__reset", { data: {} });
  const agents = ["Research Agent", "Lean Reviewer"].map(
    (name, index): TeamAgent => ({
      id: "agent-" + index,
      revision: 1,
      name,
      description: "",
      connection_id: connection.id,
      avatar: "book",
      starters: [],
      instructions: "",
    }),
  );
  const work = {
    id: "4b9987f9-9836-485b-892f-4f11ca4fc215",
    title: "Review model assumptions",
    agent_id: "agent-1",
    agent_name: "Former Reviewer",
    status: "delivered",
  } satisfies Partial<AgentWorkSummary>;
  const when = "2026-11-21T01:00:00Z";
  const threads: Conversation[] = [];
  const created: ({ agent_id: string; title: string; request_id: string } & ConversationAnchor)[] = [];
  const previews: ConversationRequest[] = [];
  const sends: unknown[] = [];
  let accept = () => {};
  const canAccept = new Promise<void>((resolve) => (accept = resolve));
  await page.route("**/api/team-agents", (route) => route.fulfill({ json: { agents } }));
  await page.route("**/api/model-connections", (route) => route.fulfill({ json: { connections: [connection] } }));
  await page.route("**/api/agent-work", (route) => route.fulfill({ json: { tasks: [work], available: true } }));
  await page.route(/\/api\/conversations(?:[/?]|$)/, async (route) => {
    const incoming = route.request();
    const url = new URL(incoming.url());
    if (url.pathname.endsWith("/create")) {
      const body = incoming.postDataJSON() as (typeof created)[number];
      created.push(body);
      const thread: Conversation = {
        id: crypto.randomUUID(),
        title: body.title,
        agent_id: body.agent_id,
        claim_id: body.claim_id ?? null,
        statement_id: body.statement_id ?? null,
        node_id: body.node_id ?? null,
        created_at: when,
        updated_at: when,
        running: false,
        revision: 0,
        messages: [],
      };
      threads.unshift(thread);
      return route.fulfill({ json: { thread } });
    }
    if (url.pathname.endsWith("/preview")) {
      previews.push(incoming.postDataJSON());
      return route.fulfill({
        json: {
          token: "previewed-context",
          provider: connection.provider,
          model: connection.model,
          external: true,
          outgoing: '{"scope":"selected proof node only"}',
        },
      });
    }
    if (url.pathname.endsWith("/send")) {
      const body = incoming.postDataJSON() as ConversationRequest;
      sends.push(body);
      await canAccept;
      const thread = threads.find(({ id }) => id === body.thread_id);
      if (!thread) return route.fulfill({ status: 404, json: { error: "conversation.missing" } });
      thread.revision++;
      thread.messages = [
        { id: "question", role: "user", text: body.text, at: when },
        { id: "reply", role: "assistant", text: "Check the first assumption.", at: when },
      ];
      return route.fulfill({ json: { thread } });
    }
    if (url.pathname.endsWith("/thread")) {
      return route.fulfill({ json: { thread: threads.find(({ id }) => id === url.searchParams.get("thread_id")) } });
    }
    return route.fulfill({ json: { threads } });
  });

  await page.goto("/#session=fixture");
  await openProof(page);
  const proof = page.locator(".main-proof-graph");
  const node = page.getByRole("button", { name: /^Proof obligation 2/ });
  await node.click();
  const nodeId = await node.getAttribute("data-node");
  await page.getByRole("button", { name: "Ask an Agent", exact: true }).click();
  const dock = page.getByRole("region", { name: "Agent chat", exact: true });
  await expect(dock.getByText("Context · Proof obligation 2")).toBeVisible();
  await expect(proof).toBeVisible();
  await expect(node).toHaveAttribute("aria-pressed", "true");
  expect(created).toHaveLength(0);
  // #328: with saved Agents and no conversation yet, the panel starts with the first Agent by name.
  const initial = dock.getByRole("textbox", { name: "Message Lean Reviewer" });
  await expect(initial).toBeFocused();
  await initial.press("@");
  const recipients = page.getByRole("combobox", { name: "Search Agents" });
  await expect(recipients).toBeFocused();
  await recipients.fill("lean");
  await recipients.press("Enter");
  const input = dock.getByRole("textbox", { name: "Message Lean Reviewer" });
  await dock.getByRole("button", { name: "Why is this proof obligation blocked?" }).click();
  await expect(input).toHaveValue("Why is this proof obligation blocked?");
  await expect(input).toBeFocused();
  expect(created).toHaveLength(0);
  expect(sends).toHaveLength(0);
  await input.fill("Check the fixture obligation.");
  await page.getByRole("button", { name: "Ask an Agent", exact: true }).click();
  await expect(input).toBeFocused();
  await expect(input).toHaveValue("Check the fixture obligation.");
  await expect(proof).toBeVisible();
  await page.locator("nav.rail").getByRole("link", { name: /^Team/ }).click();
  await expect(input).toHaveValue("Check the fixture obligation.");
  await dock.getByRole("button", { name: "Collapse Agent panel" }).click();
  await expect(dock).toBeHidden();
  await page.getByRole("button", { name: "Agent chat", exact: true }).click();
  await expect(input).toHaveValue("Check the fixture obligation.");
  expect(created).toHaveLength(0);
  expect(previews).toHaveLength(0);

  try {
    await input.press("Enter");
    await expect.poll(() => sends.length).toBe(1);
    await page.locator("nav.rail").getByRole("link", { name: "Home", exact: true }).click();
    await expect(proof).toBeVisible();
    await expect(dock.getByText("Sending…", { exact: true })).toBeVisible();
  } finally {
    accept();
  }
  await expect(dock.getByText("Check the first assumption.", { exact: true })).toBeVisible();
  expect(created).toEqual([
    {
      agent_id: "agent-1",
      title: "Proof obligation 2",
      claim_id: expect.any(String),
      statement_id: expect.any(String),
      node_id: nodeId,
      request_id: expect.any(String),
    },
  ]);
  expect(sends).toEqual([{ ...previews[0], token: "previewed-context", confirm_external: true }]);

  await input.fill("Review this follow-up only when I send it.");
  const history = dock.getByRole("checkbox", { name: "Send without earlier messages", exact: true });
  await expect(history).not.toBeChecked();
  await expect(history).toHaveAccessibleDescription(/chat history stays here/);
  await history.press("Space");
  await expect(history).toBeChecked();
  await dock.getByRole("button", { name: "Message context" }).click();
  await page.getByRole("menuitem", { name: "Request details" }).click();
  await expect(dock.locator(".conversation-request pre")).toHaveText('{"scope":"selected proof node only"}');
  expect(sends).toHaveLength(1);
  expect(previews.at(-1)).toMatchObject({ text: "Review this follow-up only when I send it.", include_history: false });
  await dock.getByRole("link", { name: "Open full conversation" }).click();
  await expect(page.getByText("Check the first assumption.", { exact: true })).toBeVisible();
  await expect(dock).toBeHidden();
  const fullDraft = page.getByRole("textbox", { name: "Message Lean Reviewer" });
  await expect(fullDraft).toHaveValue("Review this follow-up only when I send it.");
  await expect(page.getByRole("checkbox", { name: "Send without earlier messages", exact: true })).toBeChecked();
  await page.getByRole("button", { name: "Agent chat", exact: true }).click();
  await expect(fullDraft).toHaveCount(1);
  await expect(fullDraft).toBeFocused();
  await expect(dock).toBeHidden();

  await page.locator("nav.rail").getByRole("link", { name: "Home", exact: true }).click();
  await page.getByRole("button", { name: "Agent chat", exact: true }).click();
  await expect(input).toHaveValue("Review this follow-up only when I send it.");
  await dock.getByLabel("Choose an Agent", { exact: true }).click();
  await page.getByRole("option", { name: "Research Agent" }).click();
  await expect(dock.getByRole("textbox", { name: "Message Research Agent" })).toBeEmpty();
  expect(sends).toHaveLength(1);
  expect(created).toHaveLength(1);
  await dock.getByRole("button", { name: "Choose a conversation" }).click();
  await page.getByRole("option", { name: "Proof obligation 2" }).click();
  await expect(input).toHaveValue("Review this follow-up only when I send it.");
  await page.getByRole("button", { name: /^Agent activity/ }).click();
  const task = page.getByRole("link", { name: /Review model assumptions/ });
  await expect(task).toContainText("Lean Reviewer");
  await expect(task).toHaveAttribute("href", "#agent-work/" + work.id);
});

test("the compact dock distinguishes same-title chats by bound Agent and respects Chinese composition", async ({
  page,
}) => {
  await page.setViewportSize({ width: 640, height: 460 });
  await page.addInitScript(() => localStorage.setItem("research-multiplier-language", "zh-CN"));
  const agents = ["研究员", "审阅员"].map(
    (name, index): TeamAgent => ({
      id: "agent-" + index,
      revision: 1,
      name,
      connection_id: connection.id,
      description: "",
      avatar: "book",
      starters: [],
      instructions: "",
    }),
  );
  agents[0]!.avatar = "compass";
  const title = "检查引理";
  const when = "2026-11-21T01:00:00Z";
  const threads = ["agent-0", "agent-1", "missing-agent", null].map(
    (agent_id, index): Conversation => ({
      id: "thread-" + index,
      title,
      agent_id,
      claim_id: index === 1 ? "11111111-1111-4111-8111-111111111111" : null,
      statement_id: null,
      node_id: null,
      created_at: when,
      updated_at: when,
      revision: 1,
      running: false,
      messages: [
        {
          id: "message-" + index,
          role: "assistant",
          text: "先核对第一个条件。",
          at: when,
          provider: "codex-cli",
          requested_model: "test-model",
        },
      ],
    }),
  );
  const writes: string[] = [];
  await page.route("**/api/model-connections", (route) => route.fulfill({ json: { connections: [connection] } }));
  await page.route("**/api/team-agents", (route) => route.fulfill({ json: { agents } }));
  await page.route(/\/api\/conversations(?:[/?]|$)/, (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "POST") writes.push(url.pathname);
    const id = url.searchParams.get("thread_id");
    return route.fulfill({ json: id ? { thread: threads.find((thread) => thread.id === id) } : { threads } });
  });
  await page.goto("/#session=fixture");
  const launcher = page.getByRole("button", { name: "Agent 对话", exact: true });
  await launcher.click();
  const dock = page.getByRole("region", { name: "Agent 对话", exact: true });
  const picker = dock.getByRole("button", { name: "选择对话", exact: true });
  const search = page.getByRole("combobox", { name: "搜索对话" });
  await picker.press("Enter");
  for (const recipient of ["研究员", "审阅员", "Agent 资料暂不可用", "模型直聊"]) {
    await expect(page.getByRole("option", { name: `${recipient} · ${title}`, exact: true })).toBeVisible();
  }
  await search.dispatchEvent("keydown", { key: "Escape", isComposing: true });
  await expect(search).toBeFocused();
  await search.press("Escape");
  await expect(picker).toBeFocused();

  async function select(name: string) {
    await picker.press("Enter");
    await search.fill(name);
    await search.press("Enter");
    await expect(picker).toHaveAccessibleDescription(`${name} · ${title}`);
    await expect(picker).toHaveText(`${name} · ${title}`);
    return dock.getByRole("textbox", { name: `给 ${name} 发消息` });
  }
  const draft = await select("审阅员");
  const reply = dock.locator('.chat-feed [data-from="model"]');
  const avatar = reply.locator(".team-agent-avatar");
  await expect(avatar).toHaveAttribute("data-avatar", "book");
  await expect(reply.locator(".speaker")).toContainText("审阅员");
  await expect(reply.locator(".speaker")).toContainText("服务未报告实际模型");
  await expect(dock.locator(".agent-dock-scope")).toHaveText("关联课题");
  await draft.fill("先检查引理");
  await draft.dispatchEvent("compositionstart");
  await draft.dispatchEvent("keydown", { key: "Escape", isComposing: true });
  await draft.dispatchEvent("compositionend");
  await draft.dispatchEvent("keydown", { key: "Escape", keyCode: 229 });
  await expect(draft).toBeFocused();
  await draft.press("Escape");
  await expect(dock).toBeHidden();
  await expect(launcher).toBeFocused();
  await launcher.press("Enter");
  await expect(draft).toHaveValue("先检查引理");
  const other = await select("研究员");
  await expect(other).toBeEmpty();
  await expect(avatar).toHaveAttribute("data-avatar", "compass");
  await expect(reply.locator(".speaker")).toContainText("研究员");
  await expect(dock.locator(".agent-dock-scope")).toHaveCount(0);
  await other.fill("另一份草稿");
  await select("审阅员");
  await expect(draft).toHaveValue("先检查引理");
  await expect(dock.locator(".agent-dock-scope")).toHaveText("关联课题");
  await select("Agent 资料暂不可用");
  await expect(reply.locator(".speaker")).toContainText("Agent 资料暂不可用");
  await expect(avatar).toHaveCount(0);
  await expect(dock.locator("button.send")).toBeDisabled();
  await select("模型直聊");
  await expect(reply.locator(".speaker")).toContainText("test-model");
  await expect(reply.locator(".speaker")).not.toContainText("资料暂不可用");
  await expect(avatar).toHaveCount(0);
  expect(writes).toEqual([]);
});

for (const hasAgent of [true, false]) {
  test(`empty Chats and dock share a draft ${hasAgent ? "with the sole saved Agent" : "with no saved Agent"}`, async ({
    page,
    request,
  }) => {
    await request.post("/__reset", { data: {} });
    const connection = {
      id: "saved-connection",
      provider: "codex-cli",
      model: "native-default",
      label: "Fixture Codex",
      status: "connected",
      fingerprint: "f".repeat(64),
    };
    const agent: TeamAgent = {
      id: "the-only-agent",
      revision: 1,
      name: "Only Agent",
      connection_id: connection.id,
      description: "",
      avatar: "spark",
      starters: [],
      instructions: "",
    };
    const written: { path: string; body: Record<string, unknown> }[] = [];
    let thread: Conversation | undefined;
    await page.route("**/api/team-agents", (route) => route.fulfill({ json: { agents: hasAgent ? [agent] : [] } }));
    await page.route("**/api/model-connections", (route) => route.fulfill({ json: { connections: [connection] } }));
    await page.route(/\/api\/conversations(?:[/?]|$)/, (route) => {
      const path = new URL(route.request().url()).pathname;
      const when = "2026-11-22T00:00:00Z";
      if (route.request().method() === "POST") written.push({ path, body: route.request().postDataJSON() });
      if (path.endsWith("/create")) {
        thread = {
          id: "new-test-thread",
          agent_id: agent.id,
          title: "Research conversation",
          claim_id: null,
          statement_id: null,
          node_id: null,
          created_at: when,
          updated_at: when,
          revision: 0,
          running: false,
          messages: [],
        };
        return route.fulfill({ json: { thread } });
      }
      if (path.endsWith("/preview"))
        return route.fulfill({
          json: {
            token: "fixture-token",
            outgoing: "{}",
            provider: connection.provider,
            model: connection.model,
            external: true,
          },
        });
      if (path.endsWith("/send") && thread) {
        thread = {
          ...thread,
          revision: 1,
          messages: [{ id: "reply", role: "assistant", text: "Fixture reply.", at: when }],
        };
        return route.fulfill({ json: { thread } });
      }
      if (path.endsWith("/thread")) return route.fulfill({ json: { thread } });
      return route.fulfill({ json: { threads: thread ? [thread] : [] } });
    });

    await page.goto("/#session=fixture");
    await page.locator("nav.rail").getByRole("link", { name: /^Team/ }).click();
    await page.getByRole("button", { name: "Agent chat", exact: true }).click();
    const dock = page.getByRole("region", { name: "Agent chat", exact: true });
    const textbox = page.getByRole("textbox", { name: hasAgent ? "Message Only Agent" : "Write a message" });
    await expect(textbox).toBeVisible();
    const emptyHeight = (await dock.boundingBox())!.height;
    expect(emptyHeight).toBeLessThan(340);
    if (hasAgent) await expect(dock.getByLabel("Choose an Agent", { exact: true })).toContainText("Only Agent");
    else {
      await expect(dock.getByRole("link", { name: "Add an Agent" })).toHaveAttribute("href", "#team/agents");
      await expect(dock.getByRole("button", { name: "Send message" })).toBeDisabled();
    }
    const starter = "Help me plan a research task.";
    await dock.getByRole("button", { name: starter }).click();
    await expect(textbox).toHaveValue(starter);
    await expect.poll(async () => (await dock.boundingBox())!.height).toBeLessThan(emptyHeight);
    expect(written).toHaveLength(0);

    await page
      .locator("nav.rail")
      .getByRole("link", { name: /^Chats/ })
      .click();
    await expect(dock).toBeHidden();
    await expect(textbox).toHaveCount(1);
    await expect(textbox).toHaveValue(starter);
    if (!hasAgent) {
      await textbox.press("Enter");
      expect(written).toHaveLength(0);
    } else {
      await textbox.press("Enter");
      await expect(page.getByText("Fixture reply.")).toBeVisible();
      expect(written.map(({ path }) => path)).toEqual([
        "/api/conversations/create",
        "/api/conversations/preview",
        "/api/conversations/send",
      ]);
      expect(written[0]?.body).toMatchObject({ agent_id: agent.id });
      expect(written[0]?.body).not.toHaveProperty("claim_id");
      expect(written[2]?.body).toMatchObject({ text: starter, token: "fixture-token", confirm_external: true });
    }
  });
}

for (const colorScheme of ["light", "dark"] as const) {
  test(`chat suggestions follow the selected claim and node with the zoom and inspector clear in ${colorScheme}`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme });
    const writes: string[] = [];
    await page.route(/\/api\/conversations(?:[/?]|$)/, async (route) => {
      if (route.request().method() !== "GET") writes.push(route.request().url());
      await route.fulfill({ json: { threads: [] } });
    });
    await page.goto("/#session=fixture");
    await mapClaim(page, FIXTURE_CLAIM_TITLE).click();
    const launcher = page.getByRole("button", { name: "Agent chat", exact: true });
    await launcher.click();
    const dock = page.getByRole("region", { name: "Agent chat", exact: true });
    const inspector = page.locator("#review");
    const input = dock.getByRole("textbox", { name: "Write a message" });
    const starters = dock.getByRole("group", { name: "Message starters", exact: true });
    const claimStarter = "Explain this claim and its assumptions.";
    await expect(starters.getByRole("button", { name: claimStarter })).toBeVisible();
    await expect(dock).toHaveCSS("position", "fixed");
    await expect(dock.getByText("Only this draft will be sent", { exact: true })).toBeVisible();
    await expect(dock.getByText(/^Context ·/)).toHaveCount(0);
    await starters.getByRole("button", { name: claimStarter }).click();
    await expect(input).toHaveValue(claimStarter);
    expect(writes).toEqual([]);
    await input.clear();
    await inspector.getByRole("button", { name: "Open proof", exact: true }).click();
    const proof = page.locator(".main-proof-graph");
    await proof.getByRole("button", { name: /^Proof obligation 2/ }).press("Enter");
    for (const text of [
      "Why is this proof obligation blocked?",
      "Which existing results could prove this obligation?",
      "What would a proof task try first?",
    ]) {
      await expect(starters.getByRole("button", { name: text, exact: true })).toBeVisible();
    }
    await expect(dock.getByText(/^Context ·/)).toHaveCount(0);
    const zoom = proof.locator(".zoom");
    const [dockBox, inspectorBox, zoomBox] = await Promise.all([
      dock.boundingBox(),
      inspector.boundingBox(),
      zoom.boundingBox(),
    ]);
    expect(dockBox!.height).toBeLessThan(340);
    expect(dockBox!.x + dockBox!.width).toBeLessThanOrEqual(inspectorBox!.x);
    expect(dockBox!.y + dockBox!.height).toBeLessThanOrEqual(zoomBox!.y);
    await zoom.getByRole("button", { name: "Zoom in", exact: true }).click();

    await inspector.getByRole("button", { name: "Ask an Agent", exact: true }).click();
    await expect(dock.getByText("Context · Proof obligation 2", { exact: true })).toBeVisible();
    await expect(input).toBeFocused();
    expect(writes).toEqual([]);
  });
}

test("a saved conversation with no messages stays compact and leaves its draft usable", async ({ page }) => {
  const when = "2026-11-21T00:00:00Z";
  const thread: Conversation = {
    id: "fixture-empty",
    title: "Saved conversation",
    claim_id: null,
    statement_id: null,
    node_id: null,
    updated_at: when,
    created_at: when,
    running: false,
    revision: 0,
    messages: [],
  };
  await page.route("**/api/conversations", (route) => route.fulfill({ json: { threads: [thread] } }));
  await page.route("**/api/conversations/thread?*", (route) => route.fulfill({ json: { thread } }));
  await page.goto("/#session=fixture");
  await page.locator("nav.rail").getByRole("link", { name: /^Team/ }).click();
  await page.getByRole("button", { name: "Agent chat", exact: true }).click();
  const dock = page.getByRole("region", { name: "Agent chat", exact: true });
  await dock.getByRole("button", { name: "Choose a conversation", exact: true }).click();
  await page.getByRole("option", { name: "Saved conversation" }).click();

  const starter = dock.getByRole("button", { name: "Help me plan a research task.", exact: true });
  const draft = dock.getByRole("textbox", { name: "Write a message", exact: true });
  await expect(starter).toBeVisible();
  await expect(draft).toBeInViewport({ ratio: 1 });
  expect((await dock.boundingBox())!.height).toBeLessThan(300);
  await starter.click();
  await expect(draft).toHaveValue("Help me plan a research task.");
  await expect(draft).toBeFocused();
});
