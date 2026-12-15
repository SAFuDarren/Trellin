import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import "../i18n";
import en from "../i18n/en.json";
import { NewConversation } from "../components/NewConversation";
import { DIRECT_MODEL } from "../components/ConversationRecipients";
import { ConversationEditors } from "../shell/ConversationEditors";
import { useConversationActions, type ConversationSummary } from "./conversations";

const summary = (id: string, title: string, agentId: string | null = null): ConversationSummary => ({
  id,
  title,
  claim_id: null,
  statement_id: null,
  node_id: null,
  agent_id: agentId,
  revision: 0,
  created_at: "2026-11-20T09:00:00Z",
  updated_at: "2026-11-20T09:00:00Z",
  running: false,
  latest_turn: null,
});

afterEach(() => vi.unstubAllGlobals());

it("sends request_id on direct conversation creation and preserves explicit retries", async () => {
  const bodies: Record<string, unknown>[] = [];
  const fetch = vi.fn(async (path: string, init?: RequestInit) => {
    if (path === "/api/conversations/create") {
      const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
      bodies.push(body);
      return Response.json({ thread: summary("10000000-0000-4000-8000-000000000001", String(body.title)) });
    }
    return Response.json({ threads: [] });
  });
  vi.stubGlobal("fetch", fetch);
  const client = new QueryClient();
  const { result } = renderHook(() => useConversationActions("active"), {
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });

  const retryId = "20000000-0000-4000-8000-000000000002";
  await act(async () => {
    await result.current.create("Direct question", {}, undefined, retryId);
    await result.current.create("Direct question", {}, undefined, retryId);
    await result.current.create("Direct question", {});
    await result.current.create("Direct question", {});
    await result.current.create("Named task", {}, "30000000-0000-4000-8000-000000000003", retryId);
  });

  expect(bodies[0]).toEqual({ title: "Direct question", request_id: retryId });
  expect(bodies[1]).toEqual({ title: "Direct question", request_id: retryId });
  const third = bodies[2];
  const fourth = bodies[3];
  expect(third).toBeDefined();
  expect(fourth).toBeDefined();
  expect(third).not.toHaveProperty("agent_id");
  expect(fourth).not.toHaveProperty("agent_id");
  expect(typeof third?.request_id).toBe("string");
  expect(typeof fourth?.request_id).toBe("string");
  expect(third?.request_id).not.toBe(fourth?.request_id);
  expect(bodies[4]).toEqual({
    title: "Named task",
    agent_id: "30000000-0000-4000-8000-000000000003",
    request_id: retryId,
  });
});

it("reuses one request_id when retrying a direct conversation after a lost creation receipt", async () => {
  const connectionId = "40000000-0000-4000-8000-000000000004";
  const threadId = "50000000-0000-4000-8000-000000000005";
  const createRequests: Record<string, unknown>[] = [];
  const sentPaths: string[] = [];
  let createCalls = 0;

  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === "/api/model-connections") {
        return Response.json({
          connections: [
            {
              id: connectionId,
              provider: "codex-cli",
              label: "Codex",
              model: "gpt-fixture",
              status: "connected",
              fingerprint: "a".repeat(64),
            },
          ],
          setup: { local: [] },
        });
      }
      if (path === "/api/intake/models") {
        return Response.json({ models: [] });
      }
      if (path === "/api/conversations/create") {
        createCalls += 1;
        const body = JSON.parse(String(init?.body ?? "{}")) as Record<string, unknown>;
        createRequests.push(body);
        if (createCalls === 1) throw new TypeError("NetworkError when attempting to fetch resource.");
        return Response.json({ thread: summary(threadId, String(body.title)) });
      }
      if (path === "/api/conversations/preview") {
        sentPaths.push(path);
        return Response.json({
          token: "9999999999.sig",
          provider: "codex-cli",
          model: "gpt-fixture",
          external: true,
          limits: { max_calls: 1, timeout_seconds: 85, max_output_tokens: 2400, output_token_limit_enforced: false },
          outgoing: "{}",
        });
      }
      if (path === "/api/conversations/send") {
        sentPaths.push(path);
        return Response.json({
          thread: { ...summary(threadId, "New conversation"), messages: [], latest_error: null },
        });
      }
      return Response.json({ threads: [] });
    }),
  );

  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onCreated = vi.fn();
  render(
    <QueryClientProvider client={client}>
      <ConversationEditors session="active">
        <NewConversation session="active" agents={[]} initialRecipient={DIRECT_MODEL} onCreated={onCreated} />
      </ConversationEditors>
    </QueryClientProvider>,
  );

  const textbox = screen.getByRole<HTMLTextAreaElement>("textbox", { name: en.conversations.message });
  fireEvent.change(textbox, { target: { value: "Check the first assumption." } });

  const modelButton = screen.getByRole<HTMLButtonElement>("button", { name: en.conversations.model });
  await waitFor(() => expect(modelButton.disabled).toBe(false));
  fireEvent.click(modelButton);
  const modelOption = await screen.findByRole("option", { name: /gpt-fixture/i });
  fireEvent.click(modelOption);

  const triggerPreview = async () => {
    const contextMenu = screen.getByRole<HTMLButtonElement>("button", { name: en.conversations.contextMenu });
    fireEvent.click(contextMenu);
    const detailsItem = await screen.findByRole<HTMLButtonElement>("menuitem", {
      name: en.conversations.requestDetails,
    });
    await waitFor(() => expect(detailsItem.disabled).toBe(false));
    fireEvent.click(detailsItem);
  };

  // First attempt loses the creation response; the user's draft and creation ID are preserved.
  await triggerPreview();
  await waitFor(() => expect(createRequests).toHaveLength(1));
  expect(onCreated).not.toHaveBeenCalled();

  // Retrying the same creation intent sends the identical request_id and stops at preview without sending.
  await waitFor(() => expect(textbox.disabled).toBe(false));
  await triggerPreview();
  await waitFor(() => expect(onCreated).toHaveBeenCalledTimes(1));

  expect(createRequests).toHaveLength(2);
  const first = createRequests[0];
  const second = createRequests[1];
  expect(first).not.toHaveProperty("agent_id");
  expect(second).not.toHaveProperty("agent_id");
  expect(typeof first?.request_id).toBe("string");
  expect(second?.request_id).toBe(first?.request_id);
  expect(sentPaths).toEqual(["/api/conversations/preview"]);
});
