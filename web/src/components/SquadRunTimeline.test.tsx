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
