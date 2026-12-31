import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import type { Conversation, ConversationSummary } from "../api/conversations";
import { EmployeeStatus } from "./EmployeeChatHeader";
import { ConversationPanel } from "./ConversationPanel";
import { TeamAgentProfiles } from "./TeamAgentProfiles";

const baseThread = (id: string, title: string, overrides: Partial<ConversationSummary> = {}): ConversationSummary => ({
  id,
  title,
  agent_id: "a1111111-1111-4111-8111-111111111111",
  claim_id: null,
  statement_id: null,
  node_id: null,
  created_at: "2026-11-20T02:00:00Z",
  updated_at: "2026-11-20T02:00:00Z",
  revision: 1,
  running: false,
  ...overrides,
});

function wrap(node: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return (
    <QueryClientProvider client={client}>
      <I18nextProvider i18n={i18n}>{node}</I18nextProvider>
    </QueryClientProvider>
  );
}

describe("Live conversation activity and Team-to-Chat handoff (#106)", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
    vi.restoreAllMocks();
  });

  it("summarizes running, queued, blocked, and failed tasks while omitting zero counts", () => {
    const tasks = [
      baseThread("t-1", "A", { running: true }),
      baseThread("t-2", "B", { activity_state: "running" }),
      baseThread("t-3", "C", { activity_state: "queued" }),
      baseThread("t-4", "D", { activity_state: "blocked" }),
    ];
    const { rerender } = render(wrap(<EmployeeStatus tasks={tasks} announce />));
    expect(screen.getByRole("status").textContent).toBe("2 chat replies running · 1 queued · 1 blocked");

    rerender(wrap(<EmployeeStatus tasks={[baseThread("t-5", "Idle")]} announce />));
    expect(screen.getByRole("status").textContent).toBe("No active chat replies");
  });

  it("renders expandable sub-agent activity distinguishing workers that share one Agent profile", async () => {
    const thread: Conversation = {
      ...baseThread("aa000000-0000-4000-8000-000000000010", "Main proof check", {
        running: true,
        activity_state: "running",
      }),
      messages: [{ id: "m-1", role: "user", text: "Check both cases", at: "2026-11-20T02:00:00Z" }],
      live_events: [
        { id: "e-1", stage: "starting", message: "Accepted by workbench", at: "2026-11-20T02:00:00Z" },
        { id: "e-2", stage: "waiting", message: "Waiting for codex-cli", at: "2026-11-20T02:00:01Z" },
      ],
      child_activities: [
        {
          id: "c-1",
          thread_id: "aa000000-0000-4000-8000-000000000010",
          agent_id: "a1111111-1111-4111-8111-111111111111",
          agent_name: "Proof Scout",
          assigned_work: "Verify base case lemma",
          status: "running",
          latest_event: "Running Lean check",
          events: [],
          started_at: "2026-11-20T02:00:00Z",
          updated_at: "2026-11-20T02:00:02Z",
        },
        {
          id: "c-2",
          thread_id: "aa000000-0000-4000-8000-000000000010",
          agent_id: "a1111111-1111-4111-8111-111111111111",
          agent_name: "Proof Scout",
          assigned_work: "Search counterexample for inductive step",
          status: "blocked",
          latest_event: "Needs assumption clarification",
          events: [],
          started_at: "2026-11-20T02:00:00Z",
          updated_at: "2026-11-20T02:00:03Z",
        },
      ],
    };

    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url.includes("/api/conversations/thread")) {
        return new Response(JSON.stringify({ thread }), { status: 200 });
      }
      if (url.includes("/api/model-connections")) {
        return new Response(JSON.stringify({ connections: [] }), { status: 200 });
      }
      return new Response(JSON.stringify({ agents: [] }), { status: 200 });
    });

    render(
      wrap(
        <ConversationPanel
          session="test-session"
          thread={thread}
          onRemove={() => {}}
          employee={{
            id: "a1111111-1111-4111-8111-111111111111",
            name: "Proof Scout",
            avatar: "spark",
            connection_id: "c1111111-1111-4111-8111-111111111111",
            revision: 1,
          }}
        />,
      ),
    );

    expect(await screen.findByText(/2 sub-agents · 1 running · 1 blocked/)).toBeTruthy();
    expect(screen.getByText("Verify base case lemma")).toBeTruthy();
    expect(screen.getByText("Search counterexample for inductive step")).toBeTruthy();
    expect(screen.getByText("Running Lean check")).toBeTruthy();
    expect(screen.getByText("Needs assumption clarification")).toBeTruthy();
  });

  it("offers a direct Chat handoff action on each saved Agent row in Team", async () => {
    const agentId = "a527e4b1-854f-4bde-a2ca-db6642130b65";
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
      if (url.includes("/api/team-agents")) {
        return new Response(
          JSON.stringify({
            agents: [
              {
                id: agentId,
                revision: 1,
                connection_id: "9a33cb02-fa5c-40f4-bc2e-591c368e754e",
                name: "Proof Scout",
                description: "Checks lemmas",
                avatar: "spark",
                instructions: "Verify every step.",
                starters: [],
              },
            ],
          }),
          { status: 200 },
        );
      }
      return new Response(JSON.stringify({ connections: [] }), { status: 200 });
    });

    render(wrap(<TeamAgentProfiles session="test-session" />));

    const chatLink = await screen.findByRole("link", { name: "Chat with Proof Scout" });
    expect(chatLink.getAttribute("href")).toBe("#chat/" + encodeURIComponent("employee/" + agentId));
  });
});
