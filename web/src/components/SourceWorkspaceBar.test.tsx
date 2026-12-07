import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import "../i18n";
import type { SquadRun } from "../api/squadRuns";
import { SourceWorkspaceBar } from "./SourceWorkspaceBar";
import { SquadRunTimeline } from "./SquadRunTimeline";

const WORKSPACE_ID = "11111111-1111-4111-8111-111111111111";
const REVISION_ID = "22222222-2222-4222-8222-222222222222";
const RUN_ID = "33333333-3333-4333-8333-333333333333";
const OFFER_ID = "44444444-4444-4444-8444-444444444444";
const EXEC_TASK = "55555555-5555-4555-8555-555555555555";
const REV_TASK = "66666666-6666-4666-8666-666666666666";

function renderWithQuery(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("toggles Git worktree vs direct mode, writeback consent, and triggers desktop folder picker", async () => {
  const postMessage = vi.fn().mockResolvedValue(true);
  vi.stubGlobal("webkit", { messageHandlers: { trellinProjects: { postMessage } } });

  let mode: "direct" | "isolated" | null = null;
  let consent = {
    format_version: 1,
    consented: false,
    enabled: false,
    allowed_prefixes: [] as string[],
    updated_at: null as string | null,
  };

  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === "/api/squad-runs/source-workspace") {
      return Response.json({
        bound: true,
        folder_name: "synthetic-notes",
        is_git: true,
        isolated_kind: "worktree",
        source_revision: REVISION_ID,
        source_mode: mode,
        status: "available",
      });
    }
    if (url === "/api/squad-runs/source-mode" && init?.method === "POST") {
      const body = JSON.parse(String(init.body)) as { source_revision: string; source_mode: "direct" | "isolated" };
      mode = body.source_mode;
      return Response.json(body);
    }
    if (url === "/api/source-writeback/consent") {
      if (init?.method === "POST") {
        const body = JSON.parse(String(init.body)) as { consented?: boolean; enabled?: boolean };
        if (body.consented === true) consent = { ...consent, consented: true, enabled: true };
        if (typeof body.enabled === "boolean") consent = { ...consent, enabled: body.enabled };
      }
      return Response.json(consent);
    }
    return new Response("not found", { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);

  renderWithQuery(<SourceWorkspaceBar session="session-token" workspace={WORKSPACE_ID} />);

  const folderButton = await screen.findByRole("button", { name: "synthetic-notes" });
  expect(screen.getByText("This computer")).toBeTruthy();

  const worktreeToggle = screen.getByRole("checkbox", { name: "Worktree" }) as HTMLInputElement;
  expect(worktreeToggle.checked).toBe(true);
  expect(screen.getByText("Runs in an isolated Git worktree")).toBeTruthy();

  fireEvent.click(worktreeToggle);
  await waitFor(() => expect(screen.getByText("Working directly in folder")).toBeTruthy());
  expect(mode).toBe("direct");

  const writebackToggle = screen.getByRole("checkbox", { name: "Allow writeback" }) as HTMLInputElement;
  expect(writebackToggle.checked).toBe(false);
  fireEvent.click(writebackToggle);
  await waitFor(() => expect(writebackToggle.checked).toBe(true));
  expect(consent.consented).toBe(true);
  expect(consent.enabled).toBe(true);

  fireEvent.click(folderButton);
  await waitFor(() => expect(postMessage).toHaveBeenCalledWith({ action: "folder" }));
});

it("labels isolated mode as Isolated copy for plain non-Git folders", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url === "/api/squad-runs/source-workspace") {
        return Response.json({
          bound: true,
          folder_name: "plain-drafts",
          is_git: false,
          isolated_kind: "copy",
          source_revision: REVISION_ID,
          source_mode: "isolated",
          status: "available",
        });
      }
      if (url === "/api/source-writeback/consent") {
        return Response.json({
          format_version: 1,
          consented: false,
          enabled: false,
          allowed_prefixes: [],
          updated_at: null,
        });
      }
      return new Response("not found", { status: 404 });
    }),
  );

  renderWithQuery(<SourceWorkspaceBar session="session-token" workspace={WORKSPACE_ID} />);

  expect(await screen.findByRole("checkbox", { name: "Isolated copy" })).toBeTruthy();
  expect(screen.getByText("Runs in an isolated copy")).toBeTruthy();
});

function passedPatchRun(): SquadRun {
  const digest = "a".repeat(64);
  const reviewDigest = "b".repeat(64);
  const connection = { id: "conn", provider: "ollama-native", model: "local", fingerprint: digest };
  const limits = { wall_seconds: 60, max_output_tokens: 1000, output_token_limit_enforced: true };
  return {
    id: RUN_ID,
    offer_id: OFFER_ID,
    workspace_id: WORKSPACE_ID,
    stage: "report",
    state: "completed",
    outcome: "passed",
    created_at: "2026-12-07T00:00:00Z",
    updated_at: "2026-12-07T00:00:00Z",
    progress: { archived: false, blocker: null, responsible_agent_id: null },
    reconciliation: null,
    plan: {
      id: digest,
      workspace_id: WORKSPACE_ID,
      output: "patch",
      source_directory: { version: 1, mode: "isolated", kind: "worktree", source_revision: REVISION_ID },
      squad: {
        id: "squad-1",
        name: "Local Squad",
        revision: 1,
        template_id: "execute-and-review",
        template_version: 1,
        executor_id: "exec",
        reviewer_id: "rev",
      },
      template: {
        id: "execute-and-review",
        version: 1,
        max_rework: 1,
        stages: [
          { id: "execute", role: "executor", after: "start" },
          { id: "review", role: "reviewer", after: "execute" },
        ],
      },
      offer: { id: OFFER_ID, fingerprint: digest, inputs: [] },
    },
    scopes: {
      executor: {
        agent_id: "exec",
        agent_name: "Executor",
        agent_revision: 1,
        title: "Update note",
        external: false,
        tools: [],
        connection,
        limits,
      },
      reviewer: {
        agent_id: "rev",
        agent_name: "Reviewer",
        agent_revision: 1,
        title: "Update note",
        external: false,
        tools: [],
        connection,
        limits,
      },
    },
    steps: [
      {
        stage: "execute",
        task_id: EXEC_TASK,
        call_id: "c1",
        generation: 1,
        predecessor_id: null,
        predecessor_sha256: null,
        result_sha256: digest,
        verdict: null,
        error: null,
      },
      {
        stage: "review",
        task_id: REV_TASK,
        call_id: "c2",
        generation: 1,
        predecessor_id: EXEC_TASK,
        predecessor_sha256: digest,
        result_sha256: reviewDigest,
        verdict: "accept",
        error: null,
      },
    ],
    report: {
      id: RUN_ID,
      offer_id: OFFER_ID,
      outcome: "passed",
      receipts: [
        {
          stage: "execute",
          task_id: EXEC_TASK,
          generation: 1,
          receipt_sha256: digest,
          agent_id: "exec",
          decision: null,
        },
        {
          stage: "review",
          task_id: REV_TASK,
          generation: 1,
          receipt_sha256: reviewDigest,
          agent_id: "rev",
          decision: "accept",
        },
      ],
    },
  };
}

it("prompts for writeback consent once and then applies the reviewed patch to the folder", async () => {
  let consented = false;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url === "/api/source-writeback/consent" && init?.method === "POST") {
        consented = true;
        return Response.json({
          format_version: 1,
          consented: true,
          enabled: true,
          allowed_prefixes: [],
          updated_at: "2026-12-07T00:00:00Z",
        });
      }
      if (url === "/api/squad-runs/apply-writeback" && init?.method === "POST") {
        if (!consented) {
          return Response.json({
            run_id: RUN_ID,
            status: "consent_required",
            receipt: null,
            conflicts: [{ reason: "consent_required" }],
            fallback: "patch_export",
          });
        }
        return Response.json({
          run_id: RUN_ID,
          status: "applied",
          receipt: {
            request_id: "apply:1",
            delivery_receipt_sha256: "a".repeat(64),
            review_receipt_sha256: "b".repeat(64),
            applied_files: [{ path: "notes/draft.txt", reference_id: "r1", base_sha256: "a", new_sha256: "b" }],
          },
          conflicts: [],
          fallback: null,
        });
      }
      return new Response("not found", { status: 404 });
    }),
  );

  renderWithQuery(<SquadRunTimeline session="session-token" run={passedPatchRun()} />);

  fireEvent.click(screen.getByRole("button", { name: "Apply to folder" }));
  const allowButton = await screen.findByRole("button", { name: "Allow writeback and apply" });
  fireEvent.click(allowButton);
  await waitFor(() => expect(screen.getByText("Applied 1 file(s) to the original folder.")).toBeTruthy());
});

it("surfaces file conflict without overwriting and keeps patch download available", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input) === "/api/squad-runs/apply-writeback" && init?.method === "POST") {
        return Response.json({
          run_id: RUN_ID,
          status: "conflict",
          receipt: null,
          conflicts: [{ reason: "file_changed", path: "notes/draft.txt" }],
          fallback: "patch_export",
        });
      }
      return new Response("not found", { status: 404 });
    }),
  );

  renderWithQuery(<SquadRunTimeline session="session-token" run={passedPatchRun()} />);

  fireEvent.click(screen.getByRole("button", { name: "Apply to folder" }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("notes/draft.txt");
  expect(screen.getByRole("button", { name: "Download patch" })).toBeTruthy();
});
