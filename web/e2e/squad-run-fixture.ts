import type { Page } from "@playwright/test";
import type { ResearchOffer, SquadRun, SquadRunPreview, SquadRunRequest, SquadStep } from "../src/api/squadRuns";
import { sampleSquad, squadAgents } from "./squad-fixture";

export const workspace = "9187e4e7-2f6c-4695-912e-71d5d18e6b21";
export const fixtureRunId = "4437e5e2-4971-4ccd-bc21-ce4379ca1c07";
export const executionTask = "1d4b4b29-64d5-44b6-a08d-4c8df47e93bb";
export const reviewTask = "37c5de35-20be-4460-a185-4e2418d413b3";
const reworkTask = "386f856c-6f2b-4d4c-9a1a-12fe245bd74b";
const reworkReview = "e319e9c7-bb60-43ee-b529-02b447e86ee0";
export const executionDigest = "a".repeat(64);
export const sourceDigest = "e".repeat(64);
const now = "2026-01-09T09:00:00Z";
const stages = [
  { id: "execute", role: "executor", after: "approval" },
  { id: "review", role: "reviewer", after: "delivery" },
  { id: "rework", role: "executor", after: "return" },
  { id: "review-rework", role: "reviewer", after: "revised_delivery" },
  { id: "report", after: "terminal_outcome" },
] as const;

export const researchIssue: ResearchOffer = {
  id: "ef7abe13-dfed-4da5-95a9-9e6d81a1de6f",
  direction: {
    title: "Check the synthetic comparison",
    question: "Does the fixture preserve each receipt?",
    deliverable: "A small comparison.",
    acceptance_criteria: "Check the recorded version.",
    required_capabilities: ["work.read"],
    claim_id: null,
    proof_note: null,
  },
  inputs: [{ source_id: workspace, reference_id: "20430eef-4078-47ae-ba70-fca723c851f9", sha256: sourceDigest }],
  input_status: "ready",
  created_at: now,
};

export function previewFixture(request: SquadRunRequest, external = false, snapshot = !external): SquadRunPreview {
  const sources = snapshot
    ? { source_snapshot: { format_version: 1, sha256: sourceDigest, file_count: 1, byte_count: 8 } }
    : {};
  function scope(index: number) {
    const agent = squadAgents[index]!;
    return {
      agent_id: agent.id,
      agent_name: agent.name,
      agent_revision: agent.revision,
      title: researchIssue.direction.title,
      external,
      tools: ["read_work", "read_input_pins", "read_delivery"],
      connection: {
        id: agent.connection_id,
        provider: external ? "openai" : "ollama-native",
        model: "bounded-model",
        fingerprint: "f".repeat(64),
      },
      limits: { wall_seconds: 85, max_output_tokens: 4200, output_token_limit_enforced: true },
    };
  }
  return {
    ...request,
    plan: {
      id: "0".repeat(64),
      workspace_id: workspace,
      squad: sampleSquad,
      template: { id: sampleSquad.template_id, version: 1, max_rework: 1, stages: [...stages] },
      offer: { id: researchIssue.id, fingerprint: "9".repeat(64), inputs: researchIssue.inputs },
      ...sources,
    },
    scopes: { executor: scope(0), reviewer: scope(1) },
    token: "1768918500.synthetic-token",
    external,
    outgoing: {
      direction: researchIssue.direction,
      input_pins: researchIssue.inputs,
      role_instructions: { executor: "Check the fixture.", reviewer: "Review the recorded comparison." },
      prior_run_deliveries: true,
      ...sources,
    },
    max_calls: 4,
    max_rework: 1,
  };
}

export function runFixture(preview: SquadRunPreview, progress?: Partial<SquadRun>): SquadRun {
  return {
    id: preview.run_id,
    offer_id: preview.offer_id,
    workspace_id: workspace,
    plan: preview.plan,
    scopes: preview.scopes,
    stage: "execute",
    state: "ready",
    outcome: null,
    progress: { responsible_agent_id: preview.scopes.executor.agent_id, blocker: null, archived: false },
    steps: [],
    created_at: now,
    updated_at: now,
    report: null,
    reconciliation: null,
    ...progress,
  };
}

export const executed: SquadStep = {
  stage: "execute",
  task_id: executionTask,
  call_id: executionTask,
  generation: 1,
  predecessor_id: null,
  predecessor_sha256: null,
  result_sha256: executionDigest,
  verdict: null,
  error: null,
};
export const returned: SquadStep = {
  ...executed,
  stage: "review",
  task_id: reviewTask,
  call_id: reviewTask,
  predecessor_id: executionTask,
  predecessor_sha256: executed.result_sha256,
  result_sha256: "b".repeat(64),
  verdict: "return",
};
const reworked: SquadStep = {
  ...executed,
  stage: "rework",
  task_id: reworkTask,
  call_id: reworkTask,
  predecessor_id: reviewTask,
  predecessor_sha256: returned.result_sha256,
  result_sha256: "c".repeat(64),
};
const accepted: SquadStep = {
  ...returned,
  stage: "review-rework",
  task_id: reworkReview,
  call_id: reworkReview,
  predecessor_id: reworkTask,
  predecessor_sha256: reworked.result_sha256,
  result_sha256: "d".repeat(64),
  verdict: "accept",
};

export function completedFixture(preview: SquadRunPreview): SquadRun {
  const steps = [executed, returned, reworked, accepted];
  return runFixture(preview, {
    stage: "report",
    state: "completed",
    outcome: "passed",
    progress: { responsible_agent_id: null, blocker: null, archived: false },
    steps,
    report: {
      id: preview.run_id,
      offer_id: preview.offer_id,
      outcome: "passed",
      receipts: steps.map((step, index) => ({
        stage: step.stage,
        task_id: step.task_id,
        generation: step.generation,
        receipt_sha256: step.result_sha256!,
        agent_id: squadAgents[index % 2]!.id,
        decision: step.verdict,
      })),
    },
  });
}

export async function mockResearchOffers(page: Page, events = false) {
  await page.route("**/api/squad-runs", (route) => {
    expectRequestMethod(route.request().method());
    return route.fulfill({ json: { available: true, runs: [] } });
  });
  await page.route(/\/api\/squad-runs\/auto-claim(?:\?.*)?$/, (route) => {
    expectRequestMethod(route.request().method());
    return route.fulfill({ json: { authorizations: [] } });
  });
  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        review_identity: { workspace_id: workspace },
        ...(events
          ? { workspace_events: { workspace_id: workspace, cursor: "0", coverage: "workspace-writes-v1" } }
          : {}),
      },
    });
  });
  await page.route(`**/api/v1/workspaces/${workspace}/research-issues`, (route) => {
    expectRequestMethod(route.request().method());
    return route.fulfill({ json: { items: [researchIssue], next_cursor: null } });
  });
  await page.route(`**/api/v1/workspaces/${workspace}/research-issues/${researchIssue.id}`, (route) => {
    expectRequestMethod(route.request().method());
    return route.fulfill({ json: { issue: researchIssue } });
  });
}

function expectRequestMethod(method: string) {
  if (method !== "GET") throw new Error(`Unexpected write to the offered issue list: ${method}`);
}
