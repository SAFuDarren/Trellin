import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { TeamAgent } from "../api/teamAgents";
import { Button } from "../ui/Button";
import { TeamAgentAvatar } from "./TeamAgentAvatar";

export type RecommendedSkillAvailability = "built_in" | "optional";

export type RecommendedSkill = {
  id: string;
  availability: RecommendedSkillAvailability;
};

/** #300/#323: role templates with curated avatars and honest skill availability labels. */
export const AGENT_TEMPLATES = [
  {
    id: "prover",
    avatar: "spark",
    skills: [
      { id: "lean-core", availability: "built_in" },
      { id: "lean-search", availability: "optional" },
    ],
  },
  {
    id: "literature",
    avatar: "book",
    skills: [
      { id: "literature-search", availability: "built_in" },
      { id: "formalpedia", availability: "optional" },
    ],
  },
  {
    id: "reviewer",
    avatar: "compass",
    skills: [
      { id: "evidence-review", availability: "built_in" },
      { id: "proof-scope", availability: "built_in" },
    ],
  },
  {
    id: "planner",
    avatar: "initials",
    skills: [
      { id: "project-map", availability: "built_in" },
      { id: "research-plans", availability: "built_in" },
    ],
  },
] as const satisfies readonly {
  id: string;
  avatar: TeamAgent["avatar"];
  skills: readonly RecommendedSkill[];
}[];

export type AgentTemplateId = (typeof AGENT_TEMPLATES)[number]["id"];

export function agentTemplateSkills(template?: AgentTemplateId): readonly RecommendedSkill[] {
  return AGENT_TEMPLATES.find(({ id }) => id === template)?.skills ?? [];
}

/** A new, unsaved Agent filled from a template, or blank. The connection is chosen by the wizard. */
export function agentDraft(t: TFunction, template?: AgentTemplateId): TeamAgent {
  const chosen = AGENT_TEMPLATES.find(({ id }) => id === template);
  const text = (field: string) => (chosen ? t(`agentTemplates.roles.${chosen.id}.${field}`) : "");
  return {
    id: crypto.randomUUID(),
    revision: 0,
    connection_id: "",
    name: text("name"),
    description: text("description"),
    avatar: chosen?.avatar ?? "initials",
    instructions: text("instructions"),
    starters: chosen ? [text("starter1"), text("starter2")] : [],
  };
}

/** Recommended skills for a chosen role. Recommendations never install or grant permissions. */
export function RecommendedSkillsList({ template }: { template?: AgentTemplateId }) {
  const { t } = useTranslation();
  const skills = agentTemplateSkills(template);
  if (!skills.length) return null;
  return (
    <section className="agent-skills-section" aria-label={t("agentTemplates.skills.heading")}>
      <div className="agent-skills-head">
        <strong>{t("agentTemplates.skills.heading")}</strong>
        <span className="agent-skills-note">{t("agentTemplates.skills.disclaimer")}</span>
      </div>
      <ul className="agent-skill-list">
        {skills.map((skill) => (
          <li key={skill.id} className="agent-skill-item" data-availability={skill.availability}>
            <span className="agent-skill-name">{t(`agentTemplates.skills.items.${skill.id}.name`)}</span>
            <span className="agent-skill-status">{t(`agentTemplates.skills.availability.${skill.availability}`)}</span>
            <span className="agent-skill-desc">{t(`agentTemplates.skills.items.${skill.id}.description`)}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** The choice of roles, shown in the Add agent wizard and in an empty Chats panel. */
export function AgentTemplateList({
  onChoose,
  compact = false,
}: {
  onChoose: (template: AgentTemplateId) => void;
  compact?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <ul
      className="agent-template-list"
      data-compact={compact || undefined}
      aria-label={t("agentTemplates.roles.label")}
    >
      {AGENT_TEMPLATES.map(({ id, avatar, skills }) => {
        const name = t(`agentTemplates.roles.${id}.name`);
        return (
          <li key={id}>
            <Button unstyled type="button" className="agent-template" onClick={() => onChoose(id)}>
              <TeamAgentAvatar avatar={avatar} name={name} />
              <span className="agent-template-text">
                <strong>{name}</strong>
                <span>{t(`agentTemplates.roles.${id}.description`)}</span>
                {!compact && (
                  <span className="agent-template-skills">
                    {skills.map((skill) => (
                      <span key={skill.id} className="agent-skill-pill" data-availability={skill.availability}>
                        {t(`agentTemplates.skills.items.${skill.id}.name`)}
                        {" · "}
                        {t(`agentTemplates.skills.availability.${skill.availability}`)}
                      </span>
                    ))}
                  </span>
                )}
              </span>
            </Button>
          </li>
        );
      })}
    </ul>
  );
}
