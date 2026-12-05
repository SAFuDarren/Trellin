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
} from "../../e2e/squad-run-fixture";
import { sampleSquad } from "../../e2e/squad-fixture";
import { SquadRunApproval } from "./SquadRunApproval";
import { AgentWorkDetail } from "../pages/AgentWorkPage";
import type { SquadRunRequest } from "../api/squadRuns";
import { SquadRunTimeline } from "./SquadRunTimeline";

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
  const fetch = vi.fn((url: string, init: RequestInit) => {
    if (url === "/api/team-squads") return Response.json({ templates: [], squads: [sampleSquad] });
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
        source_revision: "fixture",
      };
    }
    return Response.json(preview);
  });
  vi.stubGlobal("fetch", fetch);
  render(
    <QueryClientProvider client={new QueryClient()}>
      <SquadRunApproval session="fixture" offer={researchIssue.id} hasInputs onApproved={vi.fn()} />
    </QueryClientProvider>,
  );
  fireEvent.change(await screen.findByRole("combobox", { name: "Squad" }), { target: { value: sampleSquad.id } });
  fireEvent.change(screen.getByRole("combobox", { name: "Delivery" }), { target: { value: "isolated" } });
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
