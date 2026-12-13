import { expect, test, type Page } from "@playwright/test";
import type { AutoAuthorization, DispatchRequest } from "../src/api/autoAssignment";
import type { SquadRun, SquadRunPreview } from "../src/api/squadRuns";
import { openDestination } from "./navigation";
import { mockSquadReads, sampleSquad, squadAgents } from "./squad-fixture";
import {
  executed,
  mockResearchOffers,
  previewFixture,
  researchIssue,
  runFixture,
  workspace,
} from "./squad-run-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

const routeBase = "/api/squad-runs/auto-claim";
const excludedSquad = {
  ...sampleSquad,
  id: "88888888-8888-4888-8888-888888888888",
  name: "General readers",
  executor_id: squadAgents[2]!.id,
};

type AuthorizationRequest = DispatchRequest & {
  confirm_external: boolean;
  token: string;
};

async function fixture(page: Page, loseApprovalReply: boolean) {
  const agents = squadAgents.map((agent) => ({ ...agent }));
  await mockResearchOffers(page, true);
  await mockSquadReads(page, () => [sampleSquad, excludedSquad], agents);
  const emit = await mockWorkspaceEvents(page, workspace);
  let preview: SquadRunPreview | undefined;
  let authorization: AutoAuthorization | undefined;
  let run: SquadRun | undefined;
  const previews: DispatchRequest[] = [];
  const approvals: AuthorizationRequest[] = [];
  const revocations: { run_id: string }[] = [];

  await page.route(`**${routeBase}?offer=${researchIssue.id}`, (route) =>
    route.fulfill({
      json: { authorizations: authorization ? [authorization] : [] },
    }),
  );
  await page.route(`**${routeBase}`, (route) =>
    route.fulfill({
      json: {
        authorizations: authorization?.state === "pending" ? [authorization] : [],
      },
    }),
  );
  await page.route("**/api/squad-runs", (route) =>
    route.fulfill({ json: { available: true, runs: run ? [run] : [] } }),
  );
  await page.route(`**/api/squad-runs?offer=${researchIssue.id}`, (route) =>
    route.fulfill({ json: { available: true, runs: run ? [run] : [] } }),
  );
  await page.route(/\/api\/squad-runs\?run=/, (route) =>
    run && new URL(route.request().url()).searchParams.get("run") === run.id
      ? route.fulfill({ json: { run } })
      : route.fulfill({ status: 404, json: { error: "agentWork.missing" } }),
  );

  await page.route(`**${routeBase}/preview`, (route) => {
    const request = route.request().postDataJSON() as DispatchRequest;
    expect(request.offer_id).toBe(researchIssue.id);
    expect(request.squad_ids).toEqual(expect.arrayContaining([sampleSquad.id, excludedSquad.id]));
    expect(request.squad_ids).toHaveLength(2);
    expect(request.run_id).toMatch(/^[a-f0-9-]{36}$/);
    previews.push(request);
    preview = previewFixture({
      run_id: request.run_id,
      offer_id: request.offer_id,
      squad_id: sampleSquad.id,
    });
    return route.fulfill({
      json: {
        ...request,
        required_tools: [],
        token: preview.token,
        candidates: [
          {
            squad_id: sampleSquad.id,
            executor_id: preview.scopes.executor.agent_id,
            reviewer_id: preview.scopes.reviewer.agent_id,
            scopes: preview.scopes,
            outgoing: preview.outgoing,
            match_reasons: ["capability_match"],
          },
        ],
        excluded: [{ squad_id: excludedSquad.id, reason: "capability.unsupported" }],
        max_calls: preview.max_calls,
        max_rework: preview.max_rework,
      },
    });
  });
  await page.route(`**${routeBase}/authorize`, (route) => {
    const request = route.request().postDataJSON() as AuthorizationRequest;
    const { run_id, offer_id, squad_ids } = previews[0]!;
    expect(request).toMatchObject({
      run_id,
      offer_id,
      squad_ids,
      token: preview?.token,
      confirm_external: false,
    });
    approvals.push(request);
    authorization = {
      id: request.run_id,
      offer_id: request.offer_id,
      state: "pending",
      run_id: null,
      executor_id: null,
      reason: "no_current_candidate",
    };
    // Commit authority before dropping the response, so the client must recover its exact receipt.
    if (loseApprovalReply) return route.abort();
    return route.fulfill({ json: { authorization } });
  });
  await page.route(`**${routeBase}/revoke`, (route) => {
    const request = route.request().postDataJSON() as (typeof revocations)[number];
    expect(request).toEqual({ run_id: authorization?.id });
    revocations.push(request);
    authorization = { ...authorization!, state: "revoked", reason: undefined };
    return route.fulfill({ json: { authorization } });
  });

  return {
    approvals,
    previews,
    revocations,
    async changeRun(id: string, transition: "review" | "blocked") {
      // The board should keep showing the approved participants after Team edits.
      agents[0]!.name = "Renamed executor";
      agents[1]!.name = "Renamed reviewer";
      const accepted = preview!;
      const reviewer = accepted.scopes.reviewer.agent_id;
      authorization = {
        id: accepted.run_id,
        offer_id: accepted.offer_id,
        state: "claimed",
        run_id: accepted.run_id,
        executor_id: accepted.scopes.executor.agent_id,
      };
      run = runFixture(accepted, {
        stage: transition === "review" ? "review" : "report",
        state: transition === "review" ? "running" : "blocked",
        outcome: transition === "review" ? null : "submission_unknown",
        progress: {
          responsible_agent_id: transition === "review" ? reviewer : null,
          blocker: transition === "review" ? null : "submission_unknown",
          archived: false,
        },
        steps: [executed],
      });
      await emit({
        id,
        type: "squad.changed",
        schema_version: 1,
        workspace_id: workspace,
        occurred_at: "2026-01-09T09:00:10Z",
        actor: { kind: "system", id: null },
        subject: { kind: "research_issue", id: researchIssue.id },
        data: {
          run_id: run.id,
          stage: run.stage,
          state: run.state,
          outcome: run.outcome,
        },
      });
    },
  };
}

function issueCard(page: Page) {
  return page.getByRole("link", {
    name: new RegExp(researchIssue.direction.title),
  });
}

async function openOffer(page: Page) {
  await page.goto("/#session=fixture");
  await openDestination(page, "Research issues");
  await issueCard(page).click();
}

async function selectSquads(page: Page) {
  const dispatch = page.getByRole("region", {
    name: "Automatic dispatch",
    exact: true,
  });
  await dispatch.getByRole("button", { name: "Set up automatic dispatch", exact: true }).click();
  await dispatch.getByRole("checkbox", { name: sampleSquad.name, exact: true }).check();
  await dispatch.getByRole("checkbox", { name: excludedSquad.name, exact: true }).check();
  return dispatch;
}

const dispatchReads = /\/api\/squad-runs\/auto-claim(?:\?offer=[^/]+)?$/;
const unavailable = { status: 503, json: { error: "Service unavailable" } };
const readFailure = "Could not read the automatic dispatch status.";

test("an unreadable dispatch status blocks assignment until a successful retry", async ({ page }) => {
  const recorded = await fixture(page, false);
  let fail = true;
  let release = () => {};
  const holdDetail = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(dispatchReads, async (route) => {
    if (route.request().url().includes("?offer=")) await holdDetail;
    return fail ? route.fulfill(unavailable) : route.fallback();
  });
  await page.goto("/#session=fixture");
  await openDestination(page, "Research issues");
  const retry = page.getByRole("button", { name: "Try again", exact: true });
  const error = page.getByText(readFailure, { exact: true });
  const manual = page.getByRole("heading", { name: "Assign a Squad" });
  await expect(error).toBeVisible();
  await expect(page.getByRole("region", { name: "Status unavailable" })).toContainText(researchIssue.direction.title);
  await expect(issueCard(page)).not.toContainText("Ready to assign a Squad");
  fail = false;
  await retry.click();
  await expect(issueCard(page)).toContainText("Ready to assign a Squad");
  await expect(error).toHaveCount(0);

  fail = true;
  await issueCard(page).click();
  await page.getByText("Properties", { exact: true }).click();
  await expect(page.locator(".research-issue-properties")).toContainText("Status unavailable");
  await expect(page.locator(".research-issue-main").getByText("Loading…", { exact: true })).toBeVisible();
  await expect(manual).toHaveCount(0);
  release();
  await expect(error).toBeVisible();
  await expect(manual).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Automatic dispatch" })).toHaveCount(0);
  fail = false;
  await retry.click();
  await expect(manual).toBeVisible();
  await expect(page.locator(".research-issue-properties")).toContainText("Backlog");
  await expect(page.getByRole("button", { name: "Set up automatic dispatch" })).toBeVisible();
  expect(recorded.approvals).toHaveLength(0);
});

test("a failed refresh discards stale assignment cues but preserves a known active run", async ({ page }) => {
  const recorded = await fixture(page, false);
  await openOffer(page);
  await selectSquads(page);
  await page.getByRole("button", { name: "Review dispatch", exact: true }).click();
  await page.getByRole("button", { name: "Authorize automatic dispatch", exact: true }).click();
  await expect(page.getByText("Waiting for an eligible Squad", { exact: true })).toBeVisible();
  const back = page.getByRole("link", { name: "All research issues", exact: true });
  await back.click();
  await expect(issueCard(page)).toContainText("Waiting for an eligible Squad");

  await page.route(dispatchReads, (route) => route.fulfill(unavailable));
  await issueCard(page).click();
  await expect(page.getByText(readFailure)).toBeVisible();
  await expect(page.getByRole("button", { name: /withdraw authorization/i })).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Assign a Squad" })).toHaveCount(0);
  await back.click();
  await expect(page.getByText(readFailure)).toBeVisible();
  await expect(issueCard(page)).not.toContainText("Waiting for an eligible Squad");
  await recorded.changeRun("1", "review");
  await expect(issueCard(page).getByText("Review", { exact: true })).toBeVisible();
  await issueCard(page).click();
  await expect(page.getByRole("link", { name: "Open active Squad run" })).toBeVisible();
  expect(recorded.approvals).toHaveLength(1);
});

test("automatic setup waits for a readable run history (#558)", async ({ page }) => {
  await fixture(page, false);
  const path = `**/api/squad-runs?offer=${researchIssue.id}`;
  await page.route(path, (route) => route.fulfill(unavailable));
  await openOffer(page);
  const retry = page.getByRole("button", { name: "Try again", exact: true });
  await expect(retry).toBeVisible();
  await expect(page.getByRole("region", { name: "Automatic dispatch" })).toHaveCount(0);
  await page.route(path, (route) => route.fulfill({ json: { available: true, runs: [] } }));
  await retry.click();
  await expect(page.getByRole("button", { name: "Set up automatic dispatch" })).toBeVisible();
});

test("servers without automatic dispatch still offer manual assignment", async ({ page }) => {
  await fixture(page, false);
  await page.route(dispatchReads, (route) =>
    route.fulfill(
      route.request().url().includes("?offer=")
        ? { status: 409, json: { error: { code: "agentWork.upgrade" } } }
        : { status: 404, json: { error: "Page unavailable." } },
    ),
  );
  await page.goto("/#session=fixture");
  await openDestination(page, "Research issues");
  await expect(issueCard(page)).toContainText("Ready to assign a Squad");
  await issueCard(page).click();
  await expect(page.getByRole("heading", { name: "Assign a Squad" })).toBeVisible();
  await expect(page.getByText(readFailure)).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Automatic dispatch" })).toHaveCount(0);
});

test("one automatic dispatch authorization follows the issue onto the board and through review", async ({ page }) => {
  const recorded = await fixture(page, true);
  await openOffer(page);
  const dispatch = await selectSquads(page);
  expect(recorded.previews).toHaveLength(0);
  expect(recorded.approvals).toHaveLength(0);

  await page.getByRole("button", { name: "Review dispatch", exact: true }).click();
  const authorize = dispatch.getByRole("button", {
    name: "Authorize automatic dispatch",
    exact: true,
  });
  await expect(authorize).toBeEnabled();
  await expect(dispatch.getByText(/^Methods Agent/)).toBeVisible();
  await expect(dispatch.getByText(/^Review Agent/)).toBeVisible();
  await expect(dispatch.getByText(/General readers.*lacks a required capability/)).toBeVisible();
  expect(recorded.previews).toHaveLength(1);
  expect(recorded.approvals).toHaveLength(0);

  await authorize.click();
  await expect(page.getByText("Waiting for an eligible Squad", { exact: true })).toBeVisible();
  await expect(authorize).toHaveCount(0);
  expect(recorded.approvals).toHaveLength(1);

  await page.getByRole("link", { name: "All research issues", exact: true }).click();
  const card = issueCard(page);
  await expect(card).toContainText("Waiting for an eligible Squad");

  // Send only committed events while staying on the board.
  await recorded.changeRun("1", "review");
  await expect(card).toContainText("Executor");
  await expect(card).toContainText("Methods Agent");
  await expect(card).toContainText("Reviewer");
  await expect(card).toContainText("Review Agent");
  await expect(card.getByText("Review", { exact: true })).toBeVisible();
  await expect(card).not.toContainText("Waiting for an eligible Squad");

  await recorded.changeRun("2", "blocked");
  await expect(card).toContainText(/provider may have received a call/i);
  await expect(card).toContainText("Methods Agent");
  await expect(card).toContainText("Review Agent");

  await page.reload();
  await expect(card).toContainText(/provider may have received a call/i);
  await expect(card).toContainText("Methods Agent");
  await expect(card).toContainText("Review Agent");
  expect(recorded.approvals).toHaveLength(1);
});

test("withdrawing pending automatic dispatch survives reopening without another approval", async ({ page }) => {
  const recorded = await fixture(page, false);
  await openOffer(page);
  await selectSquads(page);
  await page.getByRole("button", { name: "Review dispatch", exact: true }).click();
  await page.getByRole("button", { name: "Authorize automatic dispatch", exact: true }).click();
  await expect(page.getByText("Waiting for an eligible Squad", { exact: true })).toBeVisible();

  await page.reload();
  await expect(page.getByText("Waiting for an eligible Squad", { exact: true })).toBeVisible();
  expect(recorded.approvals).toHaveLength(1);

  await page.getByRole("button", { name: /withdraw authorization/i }).click();
  await expect(page.getByText("Automatic dispatch was withdrawn.", { exact: true })).toBeVisible();
  await expect(page.getByText("Waiting for an eligible Squad", { exact: true })).toHaveCount(0);
  expect(recorded.revocations).toEqual([{ run_id: recorded.previews[0]!.run_id }]);
  await page.reload();
  await expect(page.getByText("Automatic dispatch was withdrawn.", { exact: true })).toBeVisible();
  await expect(page.getByText("Waiting for an eligible Squad", { exact: true })).toHaveCount(0);
  expect(recorded.approvals).toHaveLength(1);
});
