import { expect, test, type Page } from "@playwright/test";
import type { SquadRun, SquadRunApproval, SquadRunPreview, SquadRunRequest } from "../src/api/squadRuns";
import { openDestination } from "./navigation";
import { mockSquadReads, sampleSquad } from "./squad-fixture";
import {
  completedFixture,
  executed,
  executionDigest,
  executionTask,
  fixtureRunId,
  mockResearchOffers,
  previewFixture,
  researchIssue,
  returned,
  runFixture,
  workspace,
} from "./squad-run-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

async function openOffer(page: Page) {
  await page.goto("/#session=fixture");
  await openDestination(page, "Research issues");
  await page.getByRole("link", { name: new RegExp(researchIssue.direction.title) }).click();
  await page.getByRole("combobox", { name: "Squad", exact: true }).selectOption(sampleSquad.id);
}

test("opens an offered issue and authorizes one explicitly reviewed run whose recorded handoffs survive reopening", async ({
  page,
}) => {
  await mockResearchOffers(page, true);
  const emit = await mockWorkspaceEvents(page, workspace);
  await mockSquadReads(page, () => [sampleSquad]);
  const previews: SquadRunPreview[] = [];
  const approvals: SquadRunApproval[] = [];
  const unexpectedWrites: string[] = [];
  let current: SquadRun | undefined;
  page.on("request", (request) => {
    const path = new URL(request.url()).pathname;
    if (request.method() === "POST" && !["/api/squad-runs/preview", "/api/squad-runs/approve"].includes(path)) {
      unexpectedWrites.push(path);
    }
  });
  await page.route(/\/api\/squad-runs\?offer=/, (route) =>
    route.fulfill({ json: { available: true, runs: current ? [current] : [] } }),
  );
  const reads: string[] = [];
  await page.route(/\/api\/squad-runs\?run=/, (route) => {
    const id = new URL(route.request().url()).searchParams.get("run");
    if (!id || id !== current?.id) return route.fulfill({ status: 404, json: { error: "agentWork.missing" } });
    reads.push(id);
    return route.fulfill({ json: { run: current } });
  });
  await page.route("**/api/squad-runs/preview", (route) => {
    expect(route.request().method()).toBe("POST");
    const draft = route.request().postDataJSON() as SquadRunRequest;
    expect(draft).toEqual({ run_id: expect.any(String), squad_id: sampleSquad.id, offer_id: researchIssue.id });
    const preview = previewFixture(draft, true);
    previews.push(preview);
    return route.fulfill({ json: preview });
  });
  await page.route("**/api/squad-runs/approve", (route) => {
    approvals.push(route.request().postDataJSON() as SquadRunApproval);
    current = runFixture(previews[0]!);
    // The server committed, then the approval response disappeared.
    return route.abort();
  });
  await page.route(`**/api/agent-work?task=${executionTask}`, (route) =>
    route.fulfill({
      json: {
        task: {
          id: executionTask,
          status: "delivered",
          delivery_sha256: executionDigest,
          delivery: { summary: "Exact execution receipt", body: "Recorded synthetic delivery.", checks: [] },
        },
      },
    }),
  );

  await openOffer(page);
  await page.getByRole("button", { name: "Preview Squad scope" }).click();
  const previewRegion = page.getByRole("region", { name: "Preview Squad scope" });
  await expect(previewRegion).toContainText("Up to 4 model calls and 1 round of rework.");
  await expect(previewRegion).toContainText("Methods Agent");
  await expect(previewRegion).toContainText("Review Agent");
  await expect(previewRegion.getByText(researchIssue.inputs[0]!.sha256)).toBeHidden();
  await expect(previewRegion).toContainText(researchIssue.inputs[0]!.sha256);
  const approve = page.getByRole("button", { name: "Authorize Squad run" });
  await expect(approve).toBeDisabled();
  expect(approvals).toHaveLength(0);
  await page.getByRole("checkbox", { name: /I authorize the listed content/ }).check();
  await approve.click();
  const scope = previews[0]!;
  await expect(page).toHaveURL(`/#agent-work/research-issues/run/${scope.run_id}`);
  expect(approvals).toEqual([
    {
      run_id: scope.run_id,
      squad_id: sampleSquad.id,
      offer_id: researchIssue.id,
      token: scope.token,
      confirm_external: true,
    },
  ]);
  expect(reads).toContain(scope.run_id);
  const progress = page.getByRole("region", { name: "Run progress" });
  await expect(progress).toContainText("Waiting to run");

  async function stageEvent(id: string, run: SquadRun) {
    await emit({
      id,
      type: "squad.changed",
      schema_version: 1,
      workspace_id: workspace,
      occurred_at: "2026-01-09T09:00:10Z",
      actor: { kind: "system", id: null },
      subject: { kind: "research_issue", id: researchIssue.id },
      data: { run_id: run.id, stage: run.stage, state: run.state, outcome: run.outcome },
    });
  }
  current = runFixture(scope, { stage: "rework", steps: [executed, returned] });
  await stageEvent("1", current);
  await expect(progress).toContainText("Rework");
  await expect(page.getByText("Returned for rework", { exact: true })).toBeVisible();

  current = completedFixture(scope);
  await stageEvent("2", current);
  await expect(page.getByRole("heading", { name: "Final report" })).toBeVisible();
  await expect(page.getByText("The reviewer accepted the final delivery.")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Review of rework · Review Agent/ })).toBeVisible();
  await page.getByRole("button", { name: "View Execution delivery" }).click();
  await expect(page.getByRole("heading", { name: "Exact execution receipt" })).toBeVisible();

  await page.reload();
  await expect(page.getByRole("heading", { name: "Final report" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Authorize Squad run" })).toHaveCount(0);
  expect(approvals).toHaveLength(1);
  expect(unexpectedWrites).toEqual([]);
});

test("a stale authority response invalidates consent and requires a fresh preview", async ({ page }) => {
  await mockResearchOffers(page);
  await mockSquadReads(page, () => [sampleSquad]);
  const previews: SquadRunRequest[] = [];
  const attempts: SquadRunApproval[] = [];
  await page.route(/\/api\/squad-runs\?offer=/, (route) => route.fulfill({ json: { available: true, runs: [] } }));
  await page.route("**/api/squad-runs/preview", (route) => {
    const request = route.request().postDataJSON() as SquadRunRequest;
    previews.push(request);
    return route.fulfill({
      json: { ...previewFixture(request, true), token: `1768918500.version-${previews.length}` },
    });
  });
  await page.route("**/api/squad-runs/approve", (route) => {
    attempts.push(route.request().postDataJSON() as SquadRunApproval);
    return route.fulfill({ status: 409, json: { error: "agentWork.stale" } });
  });
  await openOffer(page);
  const preview = page.getByRole("button", { name: "Preview Squad scope" });
  const approve = page.getByRole("button", { name: "Authorize Squad run" });
  const agreement = page.getByRole("checkbox", { name: /I authorize the listed content/ });
  await preview.click();
  await agreement.check();
  await approve.click();
  await expect(page.getByRole("alert")).toHaveText(/This scope or its approval expired or changed/);
  await expect(approve).toHaveCount(0);
  await preview.click();
  await expect(agreement).not.toBeChecked();
  await expect(approve).toBeDisabled();
  expect(previews).toEqual([previews[0], previews[0]]);
  expect(attempts).toHaveLength(1);
});

test("opens an archived blocked run by its ID and keeps the record read-only", async ({ page }) => {
  const scope = previewFixture({ run_id: fixtureRunId, offer_id: researchIssue.id, squad_id: sampleSquad.id });
  const archived = runFixture(scope, {
    archived_workspace_id: workspace,
    stage: "report",
    state: "blocked",
    outcome: "submission_unknown",
    progress: { responsible_agent_id: null, blocker: "submission_unknown", archived: true },
    report: { id: fixtureRunId, offer_id: researchIssue.id, outcome: "submission_unknown", receipts: [] },
  });
  const runRequests: string[] = [];
  await page.route(/\/api\/squad-runs(?:\/|\?)/, (route) => {
    const url = new URL(route.request().url());
    runRequests.push(`${route.request().method()} ${url.pathname}${url.search}`);
    if (url.searchParams.get("run") === fixtureRunId) return route.fulfill({ json: { run: archived } });
    throw new Error("Unexpected run request");
  });
  await page.goto("/#session=fixture");
  await page.goto(`/#agent-work/research-issues/run/${fixtureRunId}`);
  await expect(page.getByText("This run was restored from an archive and is read-only.")).toBeVisible();
  await expect(page.getByRole("alert")).toHaveText(/The provider may have received a call/);
  await expect(page.getByRole("heading", { name: "Final report" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Authorize Squad run" })).toHaveCount(0);
  expect(runRequests).toEqual([`GET /api/squad-runs?run=${fixtureRunId}`]);
});

test("uses the project mode only for patch work and explicitly retires the accepted directory", async ({ page }) => {
  const revision = "6eb78d36-9674-4864-ae6d-4ed90e2dfef2";
  const request = {
    run_id: fixtureRunId,
    offer_id: researchIssue.id,
    squad_id: sampleSquad.id,
    output: "patch" as const,
    source_mode: "isolated" as const,
  };
  const preview = previewFixture(request);
  preview.plan.output = "patch";
  preview.plan.source_directory = { version: 1, mode: "isolated", kind: "copy", source_revision: revision };
  const final = completedFixture(preview);
  const base = "/api/squad-runs";
  let preferred = "direct";
  let saved = 0;
  let checked = 0;
  let retired = 0;
  await mockResearchOffers(page);
  await mockSquadReads(page, () => [sampleSquad]);
  await page.route(/\/api\/squad-runs\?offer=/, (route) => route.fulfill({ json: { available: true, runs: [] } }));
  await page.route("**" + base + "/source-mode", (route) => {
    if (route.request().method() === "POST") {
      expect(route.request().postDataJSON()).toEqual({ source_revision: revision, source_mode: "isolated" });
      preferred = "isolated";
      saved += 1;
    }
    return route.fulfill({ json: { source_revision: revision, source_mode: preferred } });
  });
  await page.route("**" + base + "?run=" + fixtureRunId, (route) => route.fulfill({ json: { run: final } }));
  await page.route("**" + base + "/retire-directory/preview", (route) => {
    expect(route.request().postDataJSON()).toEqual({ run_id: fixtureRunId });
    checked += 1;
    return route.fulfill({
      json: { run_id: fixtureRunId, state: retired ? "retired_preserved" : "ready", token: "fixture-token" },
    });
  });
  await page.route("**" + base + "/retire-directory", (route) => {
    expect(route.request().postDataJSON()).toEqual({
      run_id: fixtureRunId,
      token: "fixture-token",
      confirm_external: false,
    });
    retired += 1;
    return route.fulfill({ json: { run_id: fixtureRunId, state: "retired_preserved" } });
  });
  await openOffer(page);
  const output = page.getByRole("combobox", { name: "Delivery" });
  await expect(output).toHaveValue("text");
  await output.selectOption("patch");
  const directory = page.getByRole("combobox", { name: "Source directory" });
  await expect(directory).toHaveValue("direct");
  await directory.selectOption("isolated");
  expect(saved).toBe(0);
  await page.getByRole("button", { name: "Use this directory mode for future patches" }).click();
  await expect(page.getByText("Project default for patches")).toBeVisible();
  expect(saved).toBe(1);
  await expect(page.getByRole("button", { name: "Authorize Squad run" })).toHaveCount(0);
  await page.goto("/#agent-work/research-issues/run/" + fixtureRunId);
  const link = page.getByRole("link", { name: "Open reviewed patch task" });
  await expect(link).toHaveAttribute("href", "#agent-work/" + final.steps.at(-2)!.task_id);
  await page.getByRole("button", { name: "Retire isolated directory" }).click();
  await expect(page.getByRole("button", { name: "Confirm retirement" })).toBeVisible();
  expect([checked, retired]).toEqual([1, 0]);
  await page.getByRole("button", { name: "Confirm retirement" }).click();
  await expect(page.getByText(/files are retained for recovery/)).toBeVisible();
  await expect(link).toBeVisible();
  expect(retired).toBe(1);
});

test("shows the compact folder + worktree mode bar and applies a reviewed patch back to the bound folder", async ({
  page,
}) => {
  const revision = "6eb78d36-9674-4864-ae6d-4ed90e2dfef2";
  const request = {
    run_id: fixtureRunId,
    offer_id: researchIssue.id,
    squad_id: sampleSquad.id,
    output: "patch" as const,
    source_mode: "isolated" as const,
  };
  const preview = previewFixture(request);
  preview.plan.output = "patch";
  preview.plan.source_directory = { version: 1, mode: "isolated", kind: "worktree", source_revision: revision };
  const final = completedFixture(preview);

  let mode: "direct" | "isolated" = "isolated";
  let consented = false;
  await mockResearchOffers(page);
  await mockSquadReads(page, () => [sampleSquad]);
  await page.route(/\/api\/squad-runs\?offer=/, (route) => route.fulfill({ json: { available: true, runs: [] } }));
  await page.route("**/api/squad-runs/source-workspace", (route) =>
    route.fulfill({
      json: {
        bound: true,
        folder_name: "synthetic-notes",
        is_git: true,
        isolated_kind: "worktree",
        source_revision: revision,
        source_mode: mode,
        status: "available",
      },
    }),
  );
  await page.route("**/api/squad-runs/source-mode", (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON() as { source_mode: "direct" | "isolated" };
      mode = body.source_mode;
    }
    return route.fulfill({ json: { source_revision: revision, source_mode: mode } });
  });
  await page.route("**/api/source-writeback/consent", (route) => {
    if (route.request().method() === "POST") {
      const body = route.request().postDataJSON() as { consented?: boolean; enabled?: boolean };
      if (body.consented === true) consented = true;
      if (body.enabled === false) consented = false;
    }
    return route.fulfill({
      json: { format_version: 1, consented, enabled: consented, allowed_prefixes: [], updated_at: null },
    });
  });
  await page.route("**/api/squad-runs?run=" + fixtureRunId, (route) => route.fulfill({ json: { run: final } }));
  await page.route("**/api/squad-runs/apply-writeback", (route) => {
    if (!consented) {
      return route.fulfill({
        json: {
          run_id: fixtureRunId,
          status: "consent_required",
          receipt: null,
          conflicts: [{ reason: "consent_required" }],
          fallback: "patch_export",
        },
      });
    }
    return route.fulfill({
      json: {
        run_id: fixtureRunId,
        status: "applied",
        receipt: {
          request_id: `apply:${fixtureRunId}`,
          delivery_receipt_sha256: final.steps.at(-2)!.result_sha256,
          review_receipt_sha256: final.steps.at(-1)!.result_sha256,
          applied_files: [{ path: "notes/draft.txt", reference_id: "r1", base_sha256: "a", new_sha256: "b" }],
        },
        conflicts: [],
        fallback: null,
      },
    });
  });

  await page.goto("/#session=fixture");
  await openDestination(page, "Research issues");
  const bar = page.getByRole("region", { name: "Working folder and mode" });
  await expect(bar).toBeVisible();
  await expect(bar).toContainText("This computer");
  await expect(bar).toContainText("synthetic-notes");
  const worktreeToggle = bar.getByRole("checkbox", { name: "Worktree" });
  await expect(worktreeToggle).toBeChecked();
  await worktreeToggle.uncheck();
  await expect(bar).toContainText("Working directly in folder");
  expect(mode).toBe("direct");

  await page.goto("/#agent-work/research-issues/run/" + fixtureRunId);
  await page.getByRole("button", { name: "Apply to folder" }).click();
  await page.getByRole("button", { name: "Allow writeback and apply" }).click();
  await expect(page.getByText("Applied 1 file(s) to the original folder.")).toBeVisible();
});
