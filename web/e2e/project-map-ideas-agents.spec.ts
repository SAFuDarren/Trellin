import { expect, test } from "@playwright/test";
import { FIXTURE_CLAIM_TITLE, mapClaim, openAddEntry } from "./project-map";
import { fixtureRunId, researchIssue, workspace } from "./squad-run-fixture";
import { mockWorkspaceEvents } from "./workspace-events";

const FIXTURE_CLAIM_ID = "11111111-1111-4111-8111-111111111111";
const OTHER_CLAIM_TITLE = "单射映射的复合";

test("adds typed research ideas anchored to existing results, labels links, and shows live named-Agent badges", async ({
  page,
}) => {
  await mockWorkspaceEvents(page, workspace);

  await page.route("**/api/project-canvas/active-agents", (route) =>
    route.fulfill({
      json: {
        agents: [
          {
            claim_id: FIXTURE_CLAIM_ID,
            run_id: fixtureRunId,
            offer_id: researchIssue.id,
            agent_id: "11111111-1111-4111-8111-111111111111",
            agent_name: "Methods Agent",
            role: "executor",
            stage: "execute",
            state: "running",
            issue_title: "Check mixing bound extension",
          },
        ],
      },
    }),
  );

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

  // Archiving the idea hides it from the active map cleanly.
  await page.getByRole("button", { name: "Corollary: Relax stationarity assumption" }).click();
  const archiveDialog = page.getByRole("dialog", { name: "Edit research idea", exact: true });
  await archiveDialog.getByRole("button", { name: "Archive idea" }).click();
  await expect(archiveDialog).toBeHidden();
  await expect(page.getByRole("button", { name: "Corollary: Relax stationarity assumption" })).toHaveCount(0);
});
