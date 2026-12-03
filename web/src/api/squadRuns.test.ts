import { afterEach, describe, expect, it, vi } from "vitest";
import { fixtureRunId, previewFixture, researchIssue, runFixture } from "../../e2e/squad-run-fixture";
import { sampleSquad } from "../../e2e/squad-fixture";
import { approveSquadRun, previewSquadRun } from "./squadRuns";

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
