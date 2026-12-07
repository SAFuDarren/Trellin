import { expect, test } from "@playwright/test";
import { FIXTURE_CLAIM_TITLE, mapClaim, openAddEntry } from "./project-map";
import { sampleSquad } from "./squad-fixture";
import { fixtureRunId, previewFixture, researchIssue, runFixture, workspace } from "./squad-run-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

const FIXTURE_CLAIM_ID = "11111111-1111-4111-8111-111111111111";
const OTHER_CLAIM_TITLE = "单射映射的复合";

test("adds typed research ideas anchored to existing results, labels links, and shows live named-Agent badges", async ({
  page,
}) => {
  await mockWorkspaceEvents(page, workspace);
  const offerForClaim = {
    ...researchIssue,
    direction: {
      ...researchIssue.direction,
      claim_id: FIXTURE_CLAIM_ID,
      title: "Check mixing bound extension",
    },
  };
  const preview = previewFixture({
    run_id: fixtureRunId,
    offer_id: offerForClaim.id,
    squad_id: sampleSquad.id,
  });
  const activeRun = runFixture(preview, {
    state: "running",
    stage: "execute",
    progress: {
      archived: false,
      blocker: null,
      responsible_agent_id: preview.scopes.executor.agent_id,
    },
  });

  await page.route("**/api/inbox", async (route) => {
    const response = await route.fetch();
    const inbox = (await response.json()) as Record<string, unknown>;
    await route.fulfill({
      json: { ...inbox, workspace_events: { workspace_id: workspace, cursor: "0", coverage: "workspace-writes" } },
    });
  });
  await page.route("**/api/v1/workspaces/*/research-issues", (route) =>
    route.fulfill({ json: { items: [offerForClaim], next_cursor: null } }),
  );
  await page.route("**/api/squad-runs", (route) => route.fulfill({ json: { available: true, runs: [activeRun] } }));

  await page.goto("/#session=fixture");
  await expect(mapClaim(page, FIXTURE_CLAIM_TITLE)).toBeVisible();

  // Live named-Agent badge surfaces on the claim card and links directly to the active Squad run.
  const agentBadge = page.locator(".project-canvas-agent-badge");
  await expect(agentBadge).toBeVisible();
  await expect(agentBadge).toContainText("Methods Agent · Execution");
  await expect(agentBadge).toHaveAttribute("href", `#agent-work/research-issues/run/${fixtureRunId}`);

  // Create an Extension idea anchored to the main claim with a potential link to a second result.
  await openAddEntry(page, "New research idea…");
  const dialog = page.getByRole("dialog", { name: "New research idea", exact: true });
  await dialog.getByLabel("Idea title").fill("Relax stationarity assumption");
  await dialog.getByLabel("Relation to existing result").selectOption("extension");
  await dialog.getByLabel("Builds on result").selectOption({ label: FIXTURE_CLAIM_TITLE });
  await dialog.getByRole("checkbox", { name: OTHER_CLAIM_TITLE }).check();
  await dialog.getByLabel("Notes and reasoning").fill("Explore weakening the mixing condition.");
  await dialog.getByRole("button", { name: "Add idea to map" }).click();
  await expect(dialog).toBeHidden();

  // Idea card and both dashed relation connectors appear on the Project Map.
  const ideaCard = page.getByRole("button", { name: "Extension: Relax stationarity assumption" });
  await expect(ideaCard).toBeVisible();
  await expect(page.locator('.project-canvas-paths [data-idea-link="true"]')).toHaveCount(2);

  // Clicking the idea opens the editor, lets the user change relation to Corollary, and offers Turn into research issue.
  await ideaCard.click();
  const editDialog = page.getByRole("dialog", { name: "Edit research idea", exact: true });
  await expect(editDialog.getByRole("link", { name: "Turn into research issue" })).toHaveAttribute(
    "href",
    `#agent-work/research-issues/new/${FIXTURE_CLAIM_ID}`,
  );
  await editDialog.getByLabel("Relation to existing result").selectOption("corollary");
  await editDialog.getByRole("button", { name: "Save idea" }).click();
  await expect(editDialog).toBeHidden();
  await expect(page.getByRole("button", { name: "Corollary: Relax stationarity assumption" })).toBeVisible();

  // Label a curated link between two results with an explicit relationship type.
  await mapClaim(page, FIXTURE_CLAIM_TITLE).focus();
  await page.keyboard.press("l");
  await mapClaim(page, OTHER_CLAIM_TITLE).click();
  const linkEdge = page.locator(".project-canvas-link").first();
  await linkEdge.focus();
  await page.keyboard.press("Enter");
  const relationSelect = page.getByLabel("Relationship type");
  await relationSelect.selectOption("extends");
  await expect(page.locator(".project-canvas-link-badge")).toHaveText("Extends");
});
