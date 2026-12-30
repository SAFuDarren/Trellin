import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import "../i18n";
import { AGENT_TEMPLATES, AgentTemplateList, RecommendedSkillsList, agentTemplateSkills } from "./AgentTemplates";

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

  it("shows explicit non-granting disclaimer inside RecommendedSkillsList", () => {
    render(<RecommendedSkillsList template="prover" />);
    const section = screen.getByRole("region", { name: "Recommended skills" });
    expect(section.textContent).toContain("does not install or grant skills");
    expect(section.textContent).toContain("Lean check");
    expect(section.textContent).toContain("Bounded Lean search");
  });
});
