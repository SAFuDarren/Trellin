import { afterEach, describe, expect, it, vi } from "vitest";
import { completedFixture, fixtureRunId, previewFixture, researchIssue, runFixture } from "../../e2e/squad-run-fixture";
import { sampleSquad } from "../../e2e/squad-fixture";
import {
  approveSquadRun,
  confirmRetirement,
  previewRetirement,
  previewSquadRun,
  reviewedPatchTask,
  saveProjectSourceMode,
  sourceModeKey,
} from "./squadRuns";

const request = { run_id: fixtureRunId, squad_id: sampleSquad.id, offer_id: researchIssue.id };
const scope = previewFixture(request);
const approval = { ...request, token: scope.token, confirm_external: false };

afterEach(() => vi.unstubAllGlobals());

describe("Squad preview and authorization", () => {
  it("keeps preview and approval distinct and returns the exact run when the approval reply is lost", async () => {
    const expected = runFixture(scope);
    const fetch = vi.fn(async (url: string) => {
      if (url.endsWith("/preview")) return Response.json(scope);
      if (url.endsWith("/approve")) throw new TypeError("connection ended before reply");
      if (url === `/api/squad-runs?run=${fixtureRunId}`) return Response.json({ run: expected });
      throw new Error("unexpected request");
    });
    vi.stubGlobal("fetch", fetch);
    await expect(previewSquadRun("session", request)).resolves.toEqual(scope);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch).toHaveBeenCalledWith(
      "/api/squad-runs/preview",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify(request),
      }),
    );
    await expect(approveSquadRun("session", approval)).resolves.toEqual(expected);
    expect(fetch).toHaveBeenLastCalledWith(
      `/api/squad-runs?run=${fixtureRunId}`,
      expect.objectContaining({ method: "GET" }),
    );
    expect(fetch).toHaveBeenCalledWith(
      "/api/squad-runs/approve",
      expect.objectContaining({
        method: "POST",
        body: JSON.stringify(approval),
      }),
    );
    expect(fetch).toHaveBeenCalledTimes(3);
  });

  it("requires both consent fields to match the selected goal and the frozen plan", async () => {
    const goal = { claim_id: fixtureRunId, frame_sha256: "a".repeat(64), wording: "Synthetic goal.", lean: "True" };
    const statement = { wording: goal.wording, lean: goal.lean };
    const selected = { ...request, output: "scope_premise_v1" as const };
    const preview = previewFixture(selected);
    preview.plan = {
      ...preview.plan,
      output: selected.output,
      goal_statement: statement,
      scope_target: {
        claim_id: goal.claim_id,
        goal_id: researchIssue.id,
        frame_sha256: goal.frame_sha256,
        contract_sha256: "b".repeat(64),
      },
    };
    const shown = { ...preview, outgoing: { ...preview.outgoing, goal_statement: statement } };
    for (const incoming of [
      { ...shown, outgoing: preview.outgoing },
      { ...shown, outgoing: { ...shown.outgoing, goal_statement: { ...statement, lean: "False" } } },
      { ...shown, outgoing: { ...shown.outgoing, goal_statement: { ...statement, private_notes: ["Another item"] } } },
      { ...shown, plan: { ...shown.plan, goal_statement: { ...statement, wording: "A different goal" } } },
    ]) {
      vi.stubGlobal(
        "fetch",
        vi.fn(() => Response.json(incoming)),
      );
      await expect(previewSquadRun("session", selected, undefined, undefined, goal)).rejects.toMatchObject({
        status: 409,
      });
    }
    vi.stubGlobal(
      "fetch",
      vi.fn(() => Response.json(shown)),
    );
    await expect(previewSquadRun("session", selected, undefined, undefined, goal)).resolves.toEqual(shown);
  });

  it.each(["isolated", "direct"] as const)(
    "binds %s patch approval and recovery to the previewed plan",
    async (mode) => {
      const patch = { ...request, output: "patch" as const, source_mode: mode };
      const preview = previewFixture(patch);
      preview.plan = {
        ...preview.plan,
        output: "patch",
        source_directory: {
          version: 1,
          mode,
          kind: mode === "direct" ? "folder" : "copy",
          source_revision: "fixture",
        },
      };
      const run = runFixture(preview);
      const different = { ...run, plan: { ...run.plan, id: "another-plan" } };
      const fetch = vi
        .fn()
        .mockResolvedValueOnce(Response.json(preview))
        .mockRejectedValueOnce(new TypeError("lost reply"))
        .mockResolvedValueOnce(Response.json({ run }))
        .mockResolvedValueOnce(Response.json({ run: different }))
        .mockResolvedValueOnce(Response.json({ ...preview, plan: { ...preview.plan, source_directory: undefined } }));
      vi.stubGlobal("fetch", fetch);
      const approved = { ...patch, token: preview.token, confirm_external: false };
      await expect(previewSquadRun("session", patch)).resolves.toEqual(preview);
      await expect(approveSquadRun("session", approved, preview.plan.id)).resolves.toEqual(run);
      await expect(approveSquadRun("session", approved, preview.plan.id)).rejects.toMatchObject({
        message: "squadRun.mismatched_record",
      });
      await expect(previewSquadRun("session", patch)).rejects.toMatchObject({ message: "squadRun.mismatched_record" });
      expect(JSON.parse(fetch.mock.calls[0]![1].body)).toEqual(patch);
      expect(JSON.parse(fetch.mock.calls[1]![1].body)).toEqual(approved);
    },
  );

  it("does not retry expired consent or display a different run as the requested record", async () => {
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(Response.json({ error: "agentWork.stale" }, { status: 409 }))
      .mockResolvedValueOnce(Response.json({ run: { ...runFixture(scope), offer_id: "a different offer" } }));
    vi.stubGlobal("fetch", fetch);
    await expect(approveSquadRun("session", approval)).rejects.toMatchObject({
      status: 409,
      message: "agentWork.stale",
    });
    expect(fetch).toHaveBeenCalledTimes(1);
    await expect(approveSquadRun("session", approval)).rejects.toMatchObject({ message: "squadRun.mismatched_record" });
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("allows an explicit retry of an unknown reply without changing the operation identity", async () => {
    const expected = runFixture(scope);
    const fetch = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("connection ended before reply"))
      .mockResolvedValueOnce(Response.json({ error: "agentWork.missing" }, { status: 404 }))
      .mockResolvedValueOnce(Response.json({ run: expected }));
    vi.stubGlobal("fetch", fetch);
    await expect(approveSquadRun("session", approval)).rejects.toMatchObject({ message: "squadRun.approval_unknown" });
    expect(fetch).toHaveBeenCalledTimes(2);
    await expect(approveSquadRun("session", approval)).resolves.toEqual(expected);
    expect(fetch.mock.calls[0]?.[1]?.body).toBe(fetch.mock.calls[2]?.[1]?.body);
  });
});

it("links only the exact accepted final patch task, including patch runs approved before directory selection", () => {
  const run = completedFixture(scope);
  expect(reviewedPatchTask(run)).toBeUndefined();
  const patch = { ...run, plan: { ...run.plan, output: "patch" as const } };
  expect(reviewedPatchTask(patch)).toBe(run.steps.at(-2)!.task_id);
  const changedReview = { ...run.steps.at(-1)!, predecessor_sha256: "changed" };
  expect(reviewedPatchTask({ ...patch, steps: [...run.steps.slice(0, -1), changedReview] })).toBeUndefined();
  expect(reviewedPatchTask({ ...patch, outcome: "stopped" })).toBeUndefined();
});

it("binds a saved preference to the returned source revision and the preview to its workspace", async () => {
  const revision = "6eb78d36-9674-4864-ae6d-4ed90e2dfef2";
  const preference = { source_revision: revision, source_mode: "direct" as const };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ...preference, source_revision: fixtureRunId }))
    .mockResolvedValueOnce(Response.json(scope))
    .mockResolvedValueOnce(Response.json(scope));
  vi.stubGlobal("fetch", fetch);
  expect(sourceModeKey("session", "one")).not.toEqual(sourceModeKey("session", "two"));
  await expect(saveProjectSourceMode("session", preference)).rejects.toMatchObject({ status: 409 });
  await expect(previewSquadRun("session", request, "different workspace")).rejects.toMatchObject({ status: 409 });
  await expect(previewSquadRun("session", request, scope.plan.workspace_id, revision)).rejects.toMatchObject({
    status: 409,
  });
});

it("rejects retirement records for another run and unexpected final states", async () => {
  const preview = { run_id: fixtureRunId, state: "ready" as const, token: "fixture-token" };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(Response.json({ ...preview, run_id: researchIssue.id }))
    .mockResolvedValueOnce(Response.json({ ...preview, state: "unknown" }))
    .mockResolvedValueOnce(Response.json({ run_id: researchIssue.id, state: "retired_preserved" }))
    .mockResolvedValueOnce(Response.json({ run_id: fixtureRunId, state: "retiring" }));
  vi.stubGlobal("fetch", fetch);
  await expect(previewRetirement("session", fixtureRunId)).rejects.toMatchObject({ status: 409 });
  await expect(previewRetirement("session", fixtureRunId)).rejects.toMatchObject({ status: 409 });
  await expect(confirmRetirement("session", researchIssue.id, preview)).rejects.toMatchObject({ status: 409 });
  expect(fetch).toHaveBeenCalledTimes(2);
  await expect(confirmRetirement("session", fixtureRunId, preview)).rejects.toMatchObject({ status: 409 });
  await expect(confirmRetirement("session", fixtureRunId, preview)).rejects.toMatchObject({ status: 409 });
});
