// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import i18n from "../i18n";
import type { TeamSkill } from "../api/teamSkills";
import { SkillsLibraryView } from "./SkillsLibraryView";

const WORKSPACE = "11111111-1111-4111-8111-111111111111";

const INITIAL_SKILL: TeamSkill = {
  id: "22222222-2222-4222-8222-222222222222",
  slug: "lean-triage",
  revision: 1,
  name: "Lean Triage",
  description: "Isolate sub-lemmas before tactic search.",
  body: "# Lean Triage\nCheck hypotheses first.",
  source_type: "folder",
  source_ref: "folder:SKILL.md",
  sha256: "a".repeat(64),
  created_at: "2026-12-28T10:00:00Z",
  updated_at: "2026-12-29T10:00:00Z",
  used_by_agents: [{ id: "33333333-3333-4333-8333-333333333333", name: "Lean Prover" }],
};

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await i18n.changeLanguage("en");
});

describe("SkillsLibraryView", () => {
  it("lists skills with agent usage links and previews external imports before saving", async () => {
    let skills: TeamSkill[] = [INITIAL_SKILL];
    const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
      if (path === "/api/team-skills/preview" && init?.method === "POST") {
        return Response.json({
          preview: {
            name: "Citation Audit",
            slug: "citation-audit",
            description: "Verify every DOI against Crossref.",
            body: "# Citation Audit\nVerify each DOI before citing.",
            source_type: "url",
            source_ref: "https://example.org/skills/citation/SKILL.md",
            sha256: "b".repeat(64),
            warnings: ["external_url_review_required"],
          },
        });
      }
      if (path === "/api/team-skills/save" && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        const created: TeamSkill = {
          id: "44444444-4444-4444-8444-444444444444",
          slug: body.slug || "citation-audit",
          revision: 1,
          name: body.name,
          description: body.description,
          body: body.body,
          source_type: body.source_type,
          source_ref: body.source_ref,
          sha256: "b".repeat(64),
          created_at: "2026-12-30T10:00:00Z",
          updated_at: "2026-12-30T10:00:00Z",
          used_by_agents: [],
        };
        skills = [...skills, created];
        return Response.json({ skill: created });
      }
      return Response.json({ workspace_id: WORKSPACE, skills });
    });
    vi.stubGlobal("fetch", fetchMock);

    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <SkillsLibraryView session="sess-skills" />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Lean Triage")).toBeTruthy();
    const agentLink = screen.getByRole("link", { name: "Lean Prover" });
    expect(agentLink.getAttribute("href")).toBe("#team/agent%2F33333333-3333-4333-8333-333333333333");

    // Open import, switch to URL, preview before saving
    fireEvent.click(screen.getByRole("button", { name: "Import skill" }));
    fireEvent.click(screen.getByRole("tab", { name: "URL" }));
    fireEvent.change(screen.getByLabelText("Skill URL (HTTPS)"), {
      target: { value: "https://example.org/skills/citation/SKILL.md" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Preview skill" }));

    expect(await screen.findByText("Citation Audit")).toBeTruthy();
    expect(screen.getByText("External URL — inspect carefully before saving")).toBeTruthy();

    // Confirm save
    fireEvent.click(screen.getByRole("button", { name: "Save to library" }));
    await waitFor(() => {
      expect(screen.getByText('Saved skill "Citation Audit".')).toBeTruthy();
    });
  });

  it("renders Chinese empty state cleanly", async () => {
    await i18n.changeLanguage("zh-CN");
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ workspace_id: WORKSPACE, skills: [] })),
    );
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <SkillsLibraryView session="sess-zh" />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("技能库中暂无技能")).toBeTruthy();
  });
});
