import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import i18n from "../i18n";
import {
  AGENT_TEMPLATES,
  AgentTemplateList,
  RecommendedSkillsList,
  agentDraft,
  agentTemplateSkills,
} from "./AgentTemplates";
import { TeamAgentWizard } from "./TeamAgentProfiles";

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await i18n.changeLanguage("en");
});

describe("AgentTemplates (#300)", () => {
  it("exposes recommended skills with honest availability labels for every role", () => {
    for (const template of AGENT_TEMPLATES) {
      const skills = agentTemplateSkills(template.id);
      expect(skills.length).toBeGreaterThan(0);
      for (const skill of skills) {
        expect(["built_in", "optional"]).toContain(skill.availability);
      }
    }
  });

  it("renders role cards with skill pills and calls onChoose", () => {
    const onChoose = vi.fn();
    render(<AgentTemplateList onChoose={onChoose} />);
    const prover = screen.getByRole("button", { name: /Lean prover/i });
    prover.click();
    expect(onChoose).toHaveBeenCalledWith("prover");
    expect(prover.textContent).toContain("Built-in");
    expect(prover.textContent).toContain("Optional · not granted");
  });

  it("shows explicit non-granting disclaimer and integrates #250 Skills library items", () => {
    const onToggle = vi.fn();
    render(
      <RecommendedSkillsList
        template="prover"
        librarySkills={[
          {
            id: "s-1",
            slug: "lean-search",
            revision: 1,
            name: "Lean Search Skill",
            description: "Installed local Lean search skill.",
            body: "# Lean Search",
            source_type: "manual",
            source_ref: "manual",
            sha256: "a".repeat(64),
            created_at: "2026-12-30T10:00:00Z",
            updated_at: "2026-12-30T10:00:00Z",
            used_by_agents: [],
          },
        ]}
        selectedSkills={[]}
        onToggleSkill={onToggle}
      />,
    );
    const section = screen.getByRole("region", { name: "Recommended skills" });
    expect(section.textContent).toContain("does not install or grant skills");
    expect(section.textContent).toContain("Installed in library");
    fireEvent.click(screen.getByRole("button", { name: "Attach" }));
    expect(onToggle).toHaveBeenCalledWith("lean-search");
  });

  it("supports AI-assisted draft approval and preserves entered text on failure fallback", async () => {
    const connId = "11111111-1111-4111-8111-111111111111";
    let failDraft = true;
    const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
      if (path === "/api/model-connections") {
        return Response.json({
          connections: [
            {
              id: connId,
              label: "Cloud Model",
              provider: "openai",
              model: "gpt-6",
              locality: "cloud",
              status: "connected",
              fingerprint: "fp-1",
            },
          ],
        });
      }
      if (path === "/api/team-skills") {
        return Response.json({ workspace_id: "w-1", skills: [] });
      }
      if (path === "/api/team-agents/draft-preview" && init?.method === "POST") {
        if (failDraft) return Response.json({ error: { code: "team_agents.connection_unavailable" } }, { status: 409 });
        return Response.json({
          preview: {
            connection_id: connId,
            recipient: "openai · gpt-6",
            external: true,
            requires_approval: true,
            payload_sha256: "b".repeat(64),
            payload_preview: "Goal: Audit proof assumptions",
          },
        });
      }
      if (path === "/api/team-agents/draft" && init?.method === "POST") {
        return Response.json({
          draft: {
            name: "Independent Method Reviewer",
            description: "Audits proof assumptions.",
            avatar: "compass",
            instructions: "Check every assumption before approving.",
            starters: ["Audit hypotheses"],
            suggested_skills: [
              {
                id: "evidence-review",
                name: "Evidence review",
                availability: "built_in",
                description: "Check evidence.",
              },
            ],
            connection_id: connId,
            external: true,
            payload_sha256: "b".repeat(64),
          },
        });
      }
      return Response.json({});
    });
    vi.stubGlobal("fetch", fetchMock);
    if (!HTMLDialogElement.prototype.showModal) {
      HTMLDialogElement.prototype.showModal = function () {
        this.setAttribute("open", "");
      };
      HTMLDialogElement.prototype.close = function () {
        this.removeAttribute("open");
      };
    }

    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <TeamAgentWizard
          session="sess-ai"
          initial={agentDraft(i18n.t)}
          initialStep="role"
          onSaved={vi.fn()}
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Draft with AI" }));
    const goalBox = screen.getByLabelText("What should this Agent help with?");
    fireEvent.change(goalBox, { target: { value: "Audit proof assumptions" } });
    const previewButton = screen.getByRole("button", { name: "Preview outgoing request" });
    await waitFor(() => expect((previewButton as HTMLButtonElement).disabled).toBe(false));

    // First attempt fails -> typed goal is preserved!
    fireEvent.click(previewButton);
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect((goalBox as HTMLTextAreaElement).value).toBe("Audit proof assumptions");

    // Retry succeeds -> shows external approval preview, then fills editable details
    failDraft = false;
    fireEvent.click(screen.getByRole("button", { name: "Preview outgoing request" }));
    expect(await screen.findByText(/openai · gpt-6/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Approve & generate draft" }));

    await waitFor(() => {
      expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("Independent Method Reviewer");
    });
  });
});
