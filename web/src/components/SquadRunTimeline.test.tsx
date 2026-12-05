import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import "../i18n";
import {
  completedFixture,
  executionDigest,
  executionTask,
  fixtureRunId,
  previewFixture,
  researchIssue,
  sourceDigest,
  workspace,
} from "../../e2e/squad-run-fixture";
import { sampleSquad } from "../../e2e/squad-fixture";
import { SquadRunApproval } from "./SquadRunApproval";
import { AgentWorkDetail } from "../pages/AgentWorkPage";
import type { SquadRunRequest } from "../api/squadRuns";
import { SquadRunTimeline } from "./SquadRunTimeline";

const revision = "6eb78d36-9674-4864-ae6d-4ed90e2dfef2";
const run = completedFixture(
  previewFixture({
    run_id: fixtureRunId,
    squad_id: sampleSquad.id,
    offer_id: researchIssue.id,
  }),
);

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it.each([true, false])(
  "loads a delivery only on demand and checks the exact recorded digest (match %s)",
  async (matching) => {
    const fetch = vi.fn(async (url: string) => {
      if (url === `/api/agent-work?task=${executionTask}`) {
        return Response.json({
          task: {
            id: executionTask,
            delivery_sha256: matching ? executionDigest : "z".repeat(64),
            delivery: { summary: "A synthetic result", body: "Recorded response.", checks: [] },
            status: "delivered",
          },
        });
      }
      if (url === `/api/squad-runs/source-snapshot?run=${fixtureRunId}`) {
        return Response.json({
          source_snapshot: run.plan.source_snapshot,
          source_files: [
            { reference_id: researchIssue.inputs[0]!.reference_id, sha256: sourceDigest, text: "Fixture source" },
          ],
        });
      }
      throw new Error("unexpected request");
    });
    vi.stubGlobal("fetch", fetch);
    const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={queries}>
        <SquadRunTimeline session="session" run={run} />
      </QueryClientProvider>,
    );
    expect(fetch).not.toHaveBeenCalled();
    expect(screen.getByText("The reviewer accepted the final delivery.")).toBeTruthy();
    // #472: low-level UUIDs and SHA-256 digests stay collapsed under Technical details by default.
    const details = document.querySelectorAll("details.technical-details");
    expect(details.length).toBeGreaterThan(0);
    for (const block of details) {
      expect(block.hasAttribute("open")).toBe(false);
    }
    fireEvent.click(screen.getByRole("button", { name: "View Execution delivery" }));
    if (matching) {
      await screen.findByText("A synthetic result");
    } else {
      await screen.findByText("The delivery matching this exact receipt could not be read.");
      expect(screen.queryByText("A synthetic result")).toBeNull();
    }
    expect(fetch).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Read approved source" }));
    await screen.findByText("Fixture source");
    expect(fetch).toHaveBeenCalledTimes(2);
  },
);

it("retires patch consent when the researcher changes the output and omits the directory for a written response", async () => {
  const sends: SquadRunRequest[] = [];
  let preferred = "direct";
  const fetch = vi.fn((url: string, init: RequestInit) => {
    if (url === "/api/team-squads") return Response.json({ templates: [], squads: [sampleSquad] });
    if (url === "/api/squad-runs/source-mode") {
      if (init.method === "POST") {
        const body = JSON.parse(String(init.body));
        expect(body).toEqual({ source_revision: revision, source_mode: "isolated" });
        preferred = body.source_mode;
      }
      return Response.json({ source_revision: revision, source_mode: preferred });
    }
    expect(url).toBe("/api/squad-runs/preview");
    const request: SquadRunRequest = JSON.parse(String(init.body));
    sends.push(request);
    const preview = previewFixture(request);
    if (request.output === "patch" && request.source_mode) {
      preview.plan.output = "patch";
      preview.plan.source_directory = {
        version: 1,
        mode: request.source_mode,
        kind: "copy",
        source_revision: revision,
      };
    }
    return Response.json(preview);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SquadRunApproval
        session="fixture"
        workspace={workspace}
        offer={researchIssue.id}
        hasInputs
        onApproved={vi.fn()}
      />
    </QueryClientProvider>,
  );
  fireEvent.change(await screen.findByRole("combobox", { name: "Squad" }), { target: { value: sampleSquad.id } });
  expect((screen.getByRole("combobox", { name: "Delivery" }) as HTMLSelectElement).value).toBe("text");
  expect(fetch.mock.calls.map(([url]) => url)).not.toContain("/api/squad-runs/source-mode");
  fireEvent.change(screen.getByRole("combobox", { name: "Delivery" }), { target: { value: "patch" } });
  await screen.findByText("Project default for patches");
  const directory = screen.getByRole("combobox", { name: "Source directory" }) as HTMLSelectElement;
  expect(directory.value).toBe("direct");
  fireEvent.change(directory, { target: { value: "isolated" } });
  expect(preferred).toBe("direct");
  fireEvent.click(screen.getByRole("button", { name: "Use this directory mode for future patches" }));
  await screen.findByText("Project default for patches");
  expect(preferred).toBe("isolated");
  expect(sends).toHaveLength(0);
  fireEvent.click(screen.getByRole("button", { name: "Preview Squad scope" }));
  expect(await screen.findByText("Isolated copy")).toBeTruthy();
  fireEvent.change(screen.getByRole("combobox", { name: "Delivery" }), { target: { value: "text" } });
  expect(screen.queryByRole("button", { name: "Authorize Squad run" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Preview Squad scope" }));
  await screen.findByRole("button", { name: "Authorize Squad run" });
  expect(sends[0]).toMatchObject({ output: "patch", source_mode: "isolated" });
  expect(sends[1]).not.toHaveProperty("output");
  expect(sends[1]).not.toHaveProperty("source_mode");
  expect(sends[1]!.run_id).not.toBe(sends[0]!.run_id);
});

it("opens the named review for the exact execution delivery from normal Work detail", async () => {
  const bound = {
    ...run,
    plan: {
      ...run.plan,
      output: "patch",
      source_directory: { version: 1, mode: "direct", kind: "folder", source_revision: "fixture" },
    },
  };
  const fetch = vi.fn((url: string, init: RequestInit) => {
    expect(init.method).toBe("GET");
    if (url === "/api/squad-runs?run=" + run.id) return Response.json({ run: bound });
    expect(url).toBe("/api/agent-work?task=" + executionTask);
    return Response.json({
      task: {
        id: executionTask,
        agent_name: run.scopes.executor.agent_name,
        title: "Synthetic task",
        mode: "draft",
        status: "delivered",
        updated_at: run.updated_at,
        delivery_sha256: executionDigest,
        squad_run: { run_id: run.id, stage: "execute" },
        delivery: { kind: "text", summary: "Fixture delivery", body: "", checks: [] },
      },
    });
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentWorkDetail session="fixture" id={executionTask} tasks={[]} />
    </QueryClientProvider>,
  );
  const review = await screen.findByRole("link", { name: "Returned for rework" });
  expect(review.getAttribute("href")).toBe("#agent-work/" + run.steps[1]!.task_id);
  expect(screen.getByText(run.scopes.executor.agent_name)).toBeTruthy();
  expect(screen.getByText(run.scopes.reviewer.agent_name)).toBeTruthy();
  expect(screen.getByText("Linked folder (read-only)")).toBeTruthy();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("keeps the accepted patch accessible through a held retirement, lost confirmation and a fresh check", async () => {
  const source = { version: 1, mode: "isolated", kind: "copy", source_revision: revision } as const;
  const isolated = { ...run, plan: { ...run.plan, output: "patch" as const, source_directory: source } };
  const calls: string[] = [];
  let state = "held";
  const fetch = vi.fn((url: string, init: RequestInit) => {
    const data = JSON.parse(String(init.body));
    calls.push(url);
    if (url.endsWith("/preview")) {
      expect(data).toEqual({ run_id: run.id });
      if (state === "held") return Response.json({ error: "agentWork.stale" }, { status: 409 });
      return Response.json({ run_id: run.id, state, token: "fixture-token" });
    }
    expect(data).toEqual({ run_id: run.id, token: "fixture-token", confirm_external: false });
    state = "retired_preserved";
    throw new TypeError("response lost");
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SquadRunTimeline session="fixture" run={isolated} />
    </QueryClientProvider>,
  );
  const patch = screen.getByRole("link", { name: "Open reviewed patch task" });
  expect(patch.getAttribute("href")).toBe("#agent-work/" + run.steps.at(-2)!.task_id);
  expect(calls).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Retire isolated directory" }));
  await screen.findByText(/Retirement is on hold/);
  state = "retiring";
  fireEvent.click(screen.getByRole("button", { name: "Check directory again" }));
  await screen.findByText(/previous move was interrupted/);
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(calls.every((url) => url.endsWith("/preview"))).toBe(true);
  fireEvent.click(screen.getByRole("button", { name: "Retire isolated directory" }));
  fireEvent.click(await screen.findByRole("button", { name: "Confirm retirement" }));
  await screen.findByText(/status could not be confirmed/);
  fireEvent.click(screen.getByRole("button", { name: "Check directory again" }));
  await screen.findByText(/files are retained for recovery/);
  expect(calls.filter((url) => !url.endsWith("/preview"))).toHaveLength(1);
  expect(patch.isConnected).toBe(true);
});

it("allows a per-run choice on an older server without a preference endpoint", async () => {
  const fetch = vi.fn((url: string) =>
    url === "/api/team-squads"
      ? Response.json({ templates: [], squads: [sampleSquad] })
      : Response.json({ error: "Page unavailable." }, { status: 404 }),
  );
  vi.stubGlobal("fetch", fetch);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SquadRunApproval
        session="fixture"
        workspace={workspace}
        offer={researchIssue.id}
        hasInputs
        onApproved={vi.fn()}
      />
    </QueryClientProvider>,
  );
  fireEvent.change(await screen.findByRole("combobox", { name: "Squad" }), { target: { value: sampleSquad.id } });
  fireEvent.change(screen.getByRole("combobox", { name: "Delivery" }), { target: { value: "patch" } });
  await screen.findByDisplayValue("Patch in an isolated directory");
  expect(screen.queryByText("Use this directory mode for future patches")).toBeNull();
  expect(screen.queryByRole("button", { name: "Authorize Squad run" })).toBeNull();
  expect(fetch).toHaveBeenCalledTimes(2);
});

it("reloads the authoritative project preference after a write response is lost without authorizing a run", async () => {
  let preferred = "direct";
  let reads = 0;
  let writes = 0;
  const fetch = vi.fn((url: string, init: RequestInit) => {
    if (url === "/api/team-squads") return Response.json({ templates: [], squads: [sampleSquad] });
    expect(url).toBe("/api/squad-runs/source-mode");
    if (init.method === "POST") {
      writes++;
      preferred = JSON.parse(String(init.body)).source_mode;
      throw new TypeError("lost response");
    }
    if (++reads === 1) return Response.json({ error: "storage unavailable" }, { status: 503 });
    return Response.json({ source_mode: preferred, source_revision: revision });
  });
  vi.stubGlobal("fetch", fetch);
  const onApproved = vi.fn();
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SquadRunApproval
        session="fixture"
        workspace={workspace}
        offer={researchIssue.id}
        hasInputs
        onApproved={onApproved}
      />
    </QueryClientProvider>,
  );
  fireEvent.change(await screen.findByRole("combobox", { name: "Squad" }), { target: { value: sampleSquad.id } });
  fireEvent.change(screen.getByRole("combobox", { name: "Delivery" }), { target: { value: "patch" } });
  await screen.findByText(/could not be loaded/);
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  await screen.findByText("Project default for patches");
  fireEvent.change(screen.getByRole("combobox", { name: "Source directory" }), { target: { value: "isolated" } });
  fireEvent.click(screen.getByRole("button", { name: "Use this directory mode for future patches" }));
  await screen.findByText("Project default for patches");
  expect(screen.queryByRole("alert")).toBeNull();
  expect([reads, writes]).toEqual([3, 1]);
  expect(onApproved).not.toHaveBeenCalled();
});

it("keeps the final review accessible in an archived isolated run without a retirement action", () => {
  const archived = {
    ...run,
    progress: { ...run.progress, archived: true },
    archived_workspace_id: workspace,
    plan: {
      ...run.plan,
      output: "patch" as const,
      source_directory: { version: 1, mode: "isolated", kind: "copy", source_revision: revision } as const,
    },
  };
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SquadRunTimeline session="fixture" run={archived} />
    </QueryClientProvider>,
  );
  expect(screen.getByRole("link", { name: "Open reviewed patch task" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Retire isolated directory" })).toBeNull();
});

it("offers a hypothesis for an eligible goal without files and retires consent when the goal changes", async () => {
  const client = new QueryClient();
  const onApproved = vi.fn();
  const goal = {
    claim_id: executionTask,
    frame_sha256: sourceDigest,
    wording: "Synthetic goal",
    lean: "(2 : Nat) = 2",
  };
  const requests: SquadRunRequest[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn((url: string, init: RequestInit) => {
      if (url === "/api/team-squads") return Response.json({ templates: [], squads: [sampleSquad] });
      expect(url).toBe("/api/squad-runs/preview");
      const body: SquadRunRequest = JSON.parse(String(init.body));
      requests.push(body);
      const preview = previewFixture(body, true);
      preview.plan.output = "scope_premise_v1";
      preview.plan.goal_statement = preview.outgoing.goal_statement = { wording: goal.wording, lean: goal.lean };
      preview.plan.scope_target = {
        claim_id: goal.claim_id,
        frame_sha256: goal.frame_sha256,
        goal_id: fixtureRunId,
        contract_sha256: executionDigest,
      };
      return Response.json(preview);
    }),
  );
  function form(current?: typeof goal) {
    return (
      <QueryClientProvider client={client}>
        <SquadRunApproval
          session="fixture"
          workspace={workspace}
          offer={researchIssue.id}
          hasInputs={false}
          goal={current}
          onApproved={onApproved}
        />
      </QueryClientProvider>
    );
  }
  const view = render(form());
  fireEvent.change(await screen.findByRole("combobox", { name: "Squad" }), { target: { value: sampleSquad.id } });
  expect(screen.queryByRole("combobox", { name: "Delivery" })).toBeNull();
  view.rerender(form(goal));
  fireEvent.change(screen.getByRole("combobox", { name: "Delivery" }), { target: { value: "scope_premise_v1" } });
  expect(screen.queryByRole("option", { name: "Patch" })).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Source directory" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Preview Squad scope" }));
  const authorize = await screen.findByRole<HTMLButtonElement>("button", { name: "Authorize Squad run" });
  expect(screen.getByText("Goal statement sent to both agents")).toBeTruthy();
  expect(screen.getByText("Lean proposition sent to both agents")).toBeTruthy();
  expect(screen.getByText(goal.lean)).toBeTruthy();
  expect(authorize.disabled).toBe(true);
  fireEvent.click(screen.getByRole("checkbox"));
  expect(authorize.disabled).toBe(false);
  view.rerender(form({ ...goal, frame_sha256: executionDigest }));
  expect(authorize.disabled).toBe(true);
  expect(requests).toHaveLength(1);
  expect(requests[0]).toMatchObject({ output: "scope_premise_v1", offer_id: researchIssue.id });
  expect(requests[0]).not.toHaveProperty("source_mode");
  expect(onApproved).not.toHaveBeenCalled();
});

it.each([true, false])("binds the report review to both final receipts (matching review %s)", async (matching) => {
  const approvedTarget = {
    goal_id: fixtureRunId,
    claim_id: executionTask,
    contract_sha256: sourceDigest,
    frame_sha256: executionDigest,
  };
  const typed = { ...run, plan: { ...run.plan, output: "scope_premise_v1" as const, scope_target: approvedTarget } };
  const receipt = (index: number) => {
    const step = typed.steps.at(index)!;
    return { task_id: step.task_id, generation: step.generation, delivery_sha256: step.result_sha256! };
  };
  const delivery = receipt(-2);
  const review = receipt(-1);
  const proposal = {
    kind: "scope_premise",
    version: 1,
    statement: {
      wording: "Synthetic additional hypothesis.",
      lean: "True",
      question: "Allow it?",
      impact: "The revised goal assumes it.",
    },
    target: { ...approvedTarget, node_id: "goal:" + approvedTarget.claim_id },
    basis: { workspace_id: workspace, run_id: run.id, offer_id: run.offer_id, delivery, accepting_review: review },
    relation: {
      kind: "proposed_scope_premise",
      source: "proposed-hypothesis:" + delivery.delivery_sha256,
      target: "proposed-revision:fixture",
    },
  };
  const fetch = vi.fn((url: string, init: RequestInit) => {
    expect(init.method).toBe("GET");
    if (url === "/api/work-results/scope-premise-preview?run=" + run.id)
      return Response.json({
        available: true,
        run: { id: run.id, offer_id: run.offer_id },
        delivery,
        accepting_review: matching ? review : receipt(1),
        proposal,
        placement: { status: "candidate", reason: "reviewed_scope_premise" },
        decision: null,
        proposal_sha256: "e".repeat(64),
      });
    expect(url).toContain(approvedTarget.claim_id + "/graph");
    return Response.json({
      claim: {
        id: approvedTarget.claim_id,
        title: "Original goal",
        premise_review: { frame_sha256: approvedTarget.frame_sha256 },
      },
      nodes: [],
      edges: [],
    });
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SquadRunTimeline session="fixture" run={typed} />
    </QueryClientProvider>,
  );
  const button = screen.getByRole("button", { name: "Review hypothesis outcome" });
  expect(fetch).not.toHaveBeenCalled();
  fireEvent.click(button);
  if (matching) {
    await screen.findByText("Synthetic additional hypothesis.");
    await screen.findByRole("link", { name: "Original goal" });
    const reason = screen.getByRole("textbox");
    fireEvent.change(reason, { target: { value: "A bounded synthetic extension." } });
    expect((screen.getByRole("button", { name: /revise/i }) as HTMLButtonElement).disabled).toBe(false);
  } else {
    await screen.findByRole("alert");
    expect(screen.queryByRole("textbox")).toBeNull();
  }
});
