// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";

const WORKSPACE = "25000000-0000-4000-8000-000000000001";
const AGENT_ID = "25000000-0000-4000-8000-000000000011";
const CONN_ID = "25000000-0000-4000-8000-000000000022";
const SKILL_ID = "25000000-0000-4000-8000-000000000033";

test("shows Agent detail instruction history and skills, previews and saves a skill, and shows runtime presence", async ({
  page,
}) => {
  let skills = [
    {
      id: SKILL_ID,
      slug: "lean-triage",
      revision: 1,
      name: "Lean Triage",
      description: "Break goals into sub-lemmas before tactic search.",
      body: "# Lean Triage\nIsolate sub-lemmas.",
      source_type: "folder",
      source_ref: "folder:SKILL.md",
      sha256: "a".repeat(64),
      created_at: "2026-12-28T10:00:00Z",
      updated_at: "2026-12-29T10:00:00Z",
      used_by_agents: [{ id: AGENT_ID, name: "Formal Prover" }],
    },
  ];

  await page.route("**/api/team-agents", (route) =>
    route.fulfill({
      json: {
        agents: [
          {
            id: AGENT_ID,
            revision: 2,
            connection_id: CONN_ID,
            name: "Formal Prover",
            description: "Checks Lean proofs step by step.",
            avatar: "spark",
            instructions: "Version 2: Always test a counterexample first.",
            starters: ["Inspect current goal"],
            skills: ["lean-triage"],
          },
        ],
      },
    }),
  );
  await page.route("**/api/team-agents/history*", (route) =>
    route.fulfill({
      json: {
        agent_id: AGENT_ID,
        versions: [
          {
            revision: 2,
            instructions: "Version 2: Always test a counterexample first.",
            saved_at: "2026-12-30T09:00:00Z",
          },
          {
            revision: 1,
            instructions: "Version 1: Prove the goal directly.",
            saved_at: "2026-12-29T09:00:00Z",
          },
        ],
      },
    }),
  );
  await page.route("**/api/team-skills/preview", (route) =>
    route.fulfill({
      json: {
        preview: {
          name: "Citation Audit",
          slug: "citation-audit",
          description: "Verify DOIs before citing.",
          body: "# Citation Audit\nVerify DOIs.",
          source_type: "folder",
          source_ref: "folder:SKILL.md",
          sha256: "c".repeat(64),
          warnings: [],
        },
      },
    }),
  );
  await page.route("**/api/team-skills/save", async (route) => {
    const body = route.request().postDataJSON();
    const created = {
      id: "25000000-0000-4000-8000-000000000044",
      slug: body.slug || "citation-audit",
      revision: 1,
      name: body.name,
      description: body.description,
      body: body.body,
      source_type: body.source_type,
      source_ref: body.source_ref,
      sha256: "c".repeat(64),
      created_at: "2026-12-30T10:00:00Z",
      updated_at: "2026-12-30T10:00:00Z",
      used_by_agents: [],
    };
    skills = [...skills, created];
    await route.fulfill({ json: { skill: created } });
  });
  await page.route("**/api/team-skills", (route) => route.fulfill({ json: { workspace_id: WORKSPACE, skills } }));
  await page.route("**/api/team-runtimes/presence", (route) =>
    route.fulfill({
      json: {
        workspace_id: WORKSPACE,
        runtimes: [
          {
            id: CONN_ID,
            name: "Local Codex",
            provider: "codex",
            state: "recently_lost",
            reason: "Connection timed out",
            last_seen_at: "2026-12-30T08:00:00Z",
            checked_at: "2026-12-30T10:00:00Z",
          },
        ],
      },
    }),
  );

  await page.goto("/#session=fixture");
  await page.evaluate((id) => {
    window.location.hash = `#team/agent%2F${id}`;
  }, AGENT_ID);

  await expect(page.getByRole("heading", { name: "Formal Prover" })).toBeVisible();
  await expect(page.getByText("Lean Triage")).toBeVisible();
  await page.getByText("Instruction history (2)").click();
  await expect(page.getByText("Version 1: Prove the goal directly.")).toBeVisible();

  // Open Skills library and preview-import a skill
  await page.getByRole("link", { name: "Open skills library" }).click();
  await expect(page.getByRole("heading", { name: "Skills" })).toBeVisible();
  await page.getByRole("button", { name: "Import skill" }).click();
  await page.getByLabel("Folder or SKILL.md path").fill("/synthetic/citation-audit");
  await page.getByRole("button", { name: "Preview skill" }).click();
  await expect(page.getByText("Citation Audit", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Save to library" }).click();
  await expect(page.getByText('Saved skill "Citation Audit".')).toBeVisible();

  // Inspect Runtimes presence state
  await page.evaluate(() => {
    window.location.hash = "#team/runtimes";
  });
  await expect(page.getByText("Recently lost")).toBeVisible();
  await expect(page.getByText("Connection timed out")).toBeVisible();
});
