import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import type { TeamAgent, TeamAgentSuggestedSkill } from "../api/teamAgents";
import type { TeamSkill } from "../api/teamSkills";
import { Button } from "../ui/Button";
import { TeamAgentAvatar } from "./TeamAgentAvatar";

export type RecommendedSkillAvailability = "installed" | "built_in" | "optional";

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

/** Recommended skills for a chosen role or AI draft. Cross-references #250 Skills library without auto-granting. */
export function RecommendedSkillsList({
  template,
  suggestedSkills,
  librarySkills,
  selectedSkills = [],
  onToggleSkill,
}: {
  template?: AgentTemplateId;
  suggestedSkills?: readonly TeamAgentSuggestedSkill[];
  librarySkills?: readonly TeamSkill[];
  selectedSkills?: readonly string[];
  onToggleSkill?: (slug: string) => void;
}) {
  const { t } = useTranslation();
  const libraryBySlug = new Map((librarySkills ?? []).map((item) => [item.slug, item]));
  const baseItems: TeamAgentSuggestedSkill[] = suggestedSkills?.length
    ? [...suggestedSkills]
    : agentTemplateSkills(template).map((skill) => {
        const installed = libraryBySlug.get(skill.id);
        return {
          id: skill.id,
          name: installed ? installed.name : t(`agentTemplates.skills.items.${skill.id}.name`),
          availability: installed ? "installed" : skill.availability,
          description: installed
            ? installed.description || t(`agentTemplates.skills.items.${skill.id}.description`)
            : t(`agentTemplates.skills.items.${skill.id}.description`),
        };
      });

  const extraLibrarySkills = (librarySkills ?? []).filter((skill) => !baseItems.some((item) => item.id === skill.slug));
  if (!baseItems.length && !extraLibrarySkills.length) return null;

  return (
    <section className="agent-skills-section" aria-label={t("agentTemplates.skills.heading")}>
      <div className="agent-skills-head">
        <strong>{t("agentTemplates.skills.heading")}</strong>
        <span className="agent-skills-note">{t("agentTemplates.skills.disclaimer")}</span>
      </div>
      {baseItems.length > 0 && (
        <ul className="agent-skill-list">
          {baseItems.map((skill) => {
            const installed = libraryBySlug.has(skill.id) || skill.availability === "installed";
            const availability: RecommendedSkillAvailability = installed ? "installed" : skill.availability;
            const attached = selectedSkills.includes(skill.id);
            return (
              <li key={skill.id} className="agent-skill-item" data-availability={availability}>
                <span className="agent-skill-name">{skill.name}</span>
                <span className="agent-skill-status">{t(`agentTemplates.skills.availability.${availability}`)}</span>
                <span className="agent-skill-desc">{skill.description}</span>
                {installed && onToggleSkill ? (
                  <Button
                    size="compact"
                    type="button"
                    variant={attached ? "primary" : "ghost"}
                    aria-pressed={attached}
                    onClick={() => onToggleSkill(skill.id)}
                  >
                    {attached ? t("agentTemplates.skills.attached") : t("agentTemplates.skills.attach")}
                  </Button>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
      {extraLibrarySkills.length > 0 && onToggleSkill && (
        <div className="agent-library-skills">
          <span className="agent-skills-note">{t("agentTemplates.skills.libraryHeading")}</span>
          <div className="agent-library-chips">
            {extraLibrarySkills.map((skill) => {
              const attached = selectedSkills.includes(skill.slug);
              return (
                <Button
                  key={skill.id}
                  size="compact"
                  type="button"
                  variant={attached ? "primary" : "ghost"}
                  aria-pressed={attached}
                  onClick={() => onToggleSkill(skill.slug)}
                >
                  {skill.name}
                </Button>
              );
            })}
          </div>
        </div>
      )}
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
