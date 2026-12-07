import { expect, test } from "@playwright/test";
import type { MethodologyPreset, Squad } from "../src/api/teamSquads";
import { openDestination } from "./navigation";
import { mockSquadReads, sampleSquad, squadAgents } from "./squad-fixture";
import { completedFixture, fixtureRunId, previewFixture, researchIssue, workspace } from "./squad-run-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

const BUILTIN_PRESET: MethodologyPreset = {
  id: "rigorous-proof",
  revision: 1,
  builtin: true,
  name: "Rigorous proof & derivation",
  summary: "State hypotheses explicitly and check boundary cases.",
  proposer_rules: "Frame verifiable acceptance criteria.",
  executor_rules: "Separate proved steps from open gaps.",
  reviewer_rules: "Check quantifier scope and edge cases.",
};

test("configures Squad workflows with Proposer and custom presets, drafts issues via Proposer, and triages decisions", async ({
  page,
}) => {
  await mockWorkspaceEvents(page, workspace);
  const presets: MethodologyPreset[] = [BUILTIN_PRESET];
  const squads: Squad[] = [];

  await mockSquadReads(page, () => squads);
  await page.route("**/api/team-squads", (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    return route.fulfill({
      json: {
        templates: [
          {
            id: "execute-and-review",
            version: 1,
            max_rework: 1,
            stages: [
              { id: "execute", role: "executor", after: "approval" },
              { id: "review", role: "reviewer", after: "delivery" },
              { id: "rework", role: "executor", after: "return" },
              { id: "review-rework", role: "reviewer", after: "revised_delivery" },
              { id: "report", after: "terminal_outcome" },
            ],
          },
        ],
        squads,
        presets,
      },
    });
  });
  await page.route("**/api/team-squads/presets/save", (route) => {
    const draft = route.request().postDataJSON() as Omit<MethodologyPreset, "builtin">;
    const saved: MethodologyPreset = { ...draft, revision: draft.revision + 1, builtin: false };
    const index = presets.findIndex((item) => item.id === saved.id);
    if (index >= 0) presets[index] = saved;
    else presets.push(saved);
    return route.fulfill({ json: { preset: saved } });
  });
  await page.route("**/api/team-squads/save", (route) => {
    const draft = route.request().postDataJSON() as Squad;
    const saved: Squad = { ...draft, revision: draft.revision + 1 };
    const index = squads.findIndex((item) => item.id === saved.id);
    if (index >= 0) squads[index] = saved;
    else squads.push(saved);
    return route.fulfill({ json: { squad: saved } });
  });
  await page.route("**/api/team-squads/propose", (route) => {
    const body = route.request().postDataJSON() as { squad_id: string; prompt: string };
    expect(body.prompt).toContain("mixing bound");
    return route.fulfill({
      json: {
        proposal: {
          title: "Check degenerate mixing bound",
          question: "Does the mixing bound hold when the transition matrix has rank 1?",
          deliverable: "Explicit counterexample or verified boundary lemma.",
          acceptance_criteria: "Verify on a 2-state chain and state exact assumptions.",
          rationale: "Checks the boundary regime first.",
          proposer_name: "Methods Agent",
          squad_name: "Research Trio",
          methodology_preset_id: presets.at(-1)!.id,
        },
      },
    });
  });

  await page.goto("/#session=fixture");
  await page.locator("nav.rail").getByRole("link", { name: /^Team/ }).click();
  await page.locator(".section-nav").getByRole("link", { name: "Squads", exact: true }).click();

  // 1. Create a reusable custom thinking & methodology preset.
  await page.getByRole("button", { name: "Add preset" }).click();
  const presetDialog = page.getByRole("dialog", { name: "Add preset" });
  await presetDialog.getByLabel("Preset name").fill("Boundary & Cost Analysis");
  await presetDialog.getByLabel("Summary").fill("Record non-ideal regimes as explicit cost terms.");
  await presetDialog.getByLabel("Proposer rules").fill("State assumptions and boundary tests.");
  await presetDialog.getByLabel("Executor rules").fill("Keep notation consistent and quantify mismatch costs.");
  await presetDialog.getByLabel("Reviewer rules").fill("Verify every boundary assumption.");
  await presetDialog.getByRole("button", { name: "Save preset" }).click();
  await expect(presetDialog).toBeHidden();
  await expect(page.getByRole("rowheader", { name: /Boundary & Cost Analysis/ })).toBeVisible();

  // 2. Configure a Squad with Proposer, Executor, Reviewer, Preset, Advancement & Promotion rules.
  await page.getByRole("button", { name: "Add Squad" }).click();
  const squadDialog = page.getByRole("dialog", { name: "Add Squad" });
  await squadDialog.getByLabel("Squad name").fill("Research Trio");
  await squadDialog.getByRole("combobox", { name: "Executor" }).selectOption(squadAgents[0]!.id);
  await squadDialog.getByRole("combobox", { name: "Reviewer" }).selectOption(squadAgents[1]!.id);
  await squadDialog.getByText("Collaboration workflow & thinking preset", { exact: true }).click();
  await squadDialog.getByRole("combobox", { name: "Proposer (optional)" }).selectOption(squadAgents[0]!.id);
  await squadDialog
    .getByRole("combobox", { name: "Thinking & methodology preset" })
    .selectOption({ label: "Boundary & Cost Analysis" });
  await squadDialog.getByRole("combobox", { name: "Stage advancement" }).selectOption("human_gate");
  await squadDialog.getByRole("combobox", { name: "Promotion after review" }).selectOption("promote_to_library");
  await squadDialog.getByLabel("Reviewer standing rules").fill("Require explicit edge-case verification.");
  await squadDialog.getByRole("button", { name: "Save Squad" }).click();
  await expect(squadDialog).toBeHidden();
  await expect(page.getByRole("row", { name: /Research Trio/ })).toContainText("Proposer: Methods Agent");
  await expect(page.getByRole("row", { name: /Research Trio/ })).toContainText("Boundary & Cost Analysis");

  // 3. Draft a new Research Issue using the Squad's Proposer Agent.
  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    await route.fulfill({
      response,
      json: {
        ...(await response.json()),
        review_identity: { workspace_id: workspace },
        workspace_events: { workspace_id: workspace, cursor: "0", coverage: "workspace-writes" },
      },
    });
  });
  const preview = previewFixture({ run_id: fixtureRunId, squad_id: sampleSquad.id, offer_id: researchIssue.id });
  const doneRun = completedFixture({
    ...preview,
    plan: {
      ...preview.plan,
      workflow: {
        promotion_policy: "promote_to_library",
        advancement_policy: "human_gate",
      },
    },
  });
  await page.route(`**/api/v1/workspaces/${workspace}/research-issues`, (route) =>
    route.fulfill({ json: { items: [researchIssue], next_cursor: null } }),
  );
  await page.route("**/api/squad-runs", (route) => route.fulfill({ json: { available: true, runs: [doneRun] } }));
  await page.route(`**/api/squad-runs?run=${doneRun.id}`, (route) => route.fulfill({ json: { run: doneRun } }));

  await openDestination(page, "Research issues");
  // Human triage filter surfaces done/ready-to-promote issues immediately.
  const decisionButton = page.getByRole("button", { name: /Needs decision · 1/ });
  await expect(decisionButton).toBeVisible();
  await decisionButton.click();
  await expect(page.getByText("Accepted · ready to promote")).toBeVisible();

  // Open the completed Squad run and confirm Promotion & Next Steps links appear.
  await page.goto(`/#agent-work/research-issues/run/${doneRun.id}`);
  await expect(page.getByText("Configured promotion rule: Promote to library & project map.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Review & promote to library" })).toHaveAttribute(
    "href",
    "#agent-work/results",
  );

  // Open New Research Issue and use Proposer Agent to draft the form fields.
  await page.goto("/#agent-work/research-issues/new");
  const proposerRegion = page.getByRole("region", { name: "Draft with Proposer Agent" });
  await expect(proposerRegion).toBeVisible();
  await proposerRegion.getByLabel("Idea or direction to propose").fill("Test the mixing bound at rank 1");
  await proposerRegion.getByRole("button", { name: "Draft issue" }).click();
  await expect(page.getByLabel("Issue title")).toHaveValue("Check degenerate mixing bound");
  await expect(page.getByLabel("Research question")).toHaveValue(
    "Does the mixing bound hold when the transition matrix has rank 1?",
  );
  await expect(proposerRegion).toContainText("Drafted by Methods Agent.");
});
