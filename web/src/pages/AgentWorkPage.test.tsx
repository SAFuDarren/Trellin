import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { setLanguage } from "../i18n";
import en from "../i18n/en.json";
import zh from "../i18n/zh-CN.json";
import { AgentWorkPage } from "./AgentWorkPage";

const workspace = "11000000-0000-4000-8000-000000000002";
const task = {
  id: "11000000-0000-4000-8000-000000000001",
  title: "Recorded task",
  mode: "draft",
  agent_name: "Drafting agent",
  status: "interrupted",
  updated_at: "2026-08-04T12:00:00Z",
};

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await setLanguage("en");
});

async function retryPreview(outgoing: string) {
  const requests: object[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      if (path === "/api/agent-work") return Response.json({ tasks: [task], available: true });
      if (path === "/api/agent-work/retry-preview") {
        return Response.json({
          outgoing,
          workspace_id: workspace,
          generation: 2,
          token: "private-task",
          agent_name: task.agent_name,
          provider: "codex-cli",
          model: "fixture",
          external: false,
          tools: [],
        });
      }
      if (path === "/api/agent-work/retry") requests.push(JSON.parse(String(init?.body)));
      return Response.json({ task });
    }),
  );
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentWorkPage session="fixture" sub={task.id} onOpenClaim={vi.fn()} activity={null} />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole("button", { name: en.agentWork.retryTask }));
  const start = await screen.findByRole("button", { name: en.agentWork.startRetry });
  expect(start).toHaveProperty("disabled", true);
  return { requests, start };
}

it("shows the approved snapshot and flags extra fields while preserving the exact message for review", async () => {
  const outgoing = JSON.stringify(
    {
      system: "Follow the project instructions.",
      user: {
        title: "Saved title",
        instructions: "Keep the line breaks.\n  Include examples.",
        criteria: "List open questions.",
        role_instructions: "Use plain language.",
        inputs: { extra: "Additional content" },
      },
    },
    null,
    2,
  );
  const { requests, start } = await retryPreview(outgoing);
  expect(screen.getByText("Saved title").closest("details")).toBeNull();
  expect(screen.getByText(/^Keep the line breaks/).textContent).toBe("Keep the line breaks.\n  Include examples.");
  expect(screen.getByText(en.reviewContent.private)).toBeTruthy();
  expect(screen.getByText(workspace).closest("details")?.open).toBe(false);
  expect(screen.getByText(en.reviewContent.extra)).toBeTruthy();
  const raw = screen.getByLabelText(en.reviewContent.original);
  expect(raw.closest("details")?.open).toBe(false);
  fireEvent.click(screen.getByText(en.reviewContent.original));
  expect(raw.closest("details")?.open).toBe(true);
  expect(raw.textContent).toBe(outgoing);
  await act(async () => {
    await setLanguage("zh-CN");
  });
  expect(screen.getByText(zh.reviewContent.private)).toBeTruthy();
  expect(screen.getByLabelText(zh.reviewContent.original).textContent).toBe(outgoing);
  expect(start).toHaveProperty("disabled", true);
  expect(requests).toEqual([]);
  fireEvent.click(screen.getByRole("checkbox", { name: zh.agentWork.authorizeLocal }));
  fireEvent.click(start);
  expect(requests).toEqual([
    {
      task_id: task.id,
      action_id: expect.any(String),
      generation: 2,
      token: "private-task",
      confirm_external: false,
    },
  ]);
});

it("never treats an unknown message format as a complete summary", async () => {
  const outgoing = '{"user":{"instructions":"Only part of this message"},"other":"Also included"}';
  await retryPreview(outgoing);
  expect(screen.getByText(en.reviewContent.unknown)).toBeTruthy();
  expect(screen.getByLabelText(en.reviewContent.original).textContent).toBe(outgoing);
  expect(screen.queryByText("Only part of this message")).toBeNull();
});

it("keeps a plain text approval readable without a structured preview", async () => {
  const outgoing = "Original task\n  as sent";
  await retryPreview(outgoing);
  const message = screen.getByLabelText(en.agentWork.outgoing);
  expect(message.closest("details")).toBeNull();
  expect(message.textContent).toBe(outgoing);
});
