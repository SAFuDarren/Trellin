import { Button } from "../ui/Button";
import { Badge } from "../ui/Badge";
import { useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useAgentWork } from "../api/agentWork";
import { useConversations } from "../api/conversations";
import { connectionChoiceLabel, useModelConnections } from "../api/modelConnections";
import { useTeam } from "../api/sections";
import { useTeamAgents, type TeamAgent } from "../api/teamAgents";
import { useTeamAgentHistory, useTeamSkills } from "../api/teamSkills";
import { EMPLOYEE_CHAT_PATH } from "../shell/route";
import { destinationHref } from "../shell/spaces";
import { measurement } from "../shell/workDescriptions";
import { buildWorkspaceActivity, type ActivityState } from "../shell/workspaceActivity";
import { timeText } from "../workbench/text";
import { Empty, PageHead } from "./SectionLayout";
import { TeamAgentAvatar } from "./TeamAgentAvatar";
import { runtimeStatus, TeamAgentWizard } from "./TeamAgentProfiles";
import { TechnicalDetails } from "./TechnicalDetails";
import { WorkspaceActivityList } from "./WorkspaceActivity";
import "../styles/team-skills.css";

export function TeamAgentDetail({
  session,
  id,
  onOpenProof,
}: {
  session: string;
  id: string;
  onOpenProof: (claimId: string, nodeId?: string) => void;
}) {
  const { t } = useTranslation();
  const profiles = useTeamAgents(session);
  const agent = profiles.data?.agents.find((entry) => entry.id === id);
  if (!agent)
    return (
      <>
        <PageHead title={t("team.pages.agents")} />
        <Empty>
          {t(
            profiles.isPending
              ? "common.loading"
              : profiles.isError
                ? "teamAgents.listFailed"
                : "teamAgents.profileMissing",
          )}
        </Empty>
      </>
    );
  return <AgentProfile session={session} agent={agent} onOpenProof={onOpenProof} />;
}

function AgentProfile({
  session,
  agent,
  onOpenProof,
}: {
  session: string;
  agent: TeamAgent;
  onOpenProof: (claimId: string, nodeId?: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const work = useAgentWork(session);
  const chats = useConversations(session);
  const connections = useModelConnections(session);
  const team = useTeam(session);
  const skillsLibrary = useTeamSkills(session);
  const history = useTeamAgentHistory(session, agent.id);
  const editTrigger = useRef<HTMLButtonElement>(null);
  const [editing, setEditing] = useState(false);
  const [notice, setNotice] = useState("");
  const [filter, setFilter] = useState<ActivityState | "all">("all");
  const tasks = work.data?.tasks.filter((task) => task.agent_id === agent.id);
  const threads = chats.data?.threads.filter((thread) => thread.agent_id === agent.id);
  const activity = buildWorkspaceActivity({ tasks, threads });
  const connection = connections.data?.connections.find((entry) => entry.id === agent.connection_id);
  const connectionStatus = connections.isPending
    ? t("common.loading")
    : connections.isError
      ? t("teamAgents.runtimesFailed")
      : runtimeStatus(t, connection);

  const sevenDaysAgo = Date.now() - 7 * 24 * 60 * 60 * 1000;
  const recentTasks = (tasks ?? []).filter((task) => {
    const ts = Date.parse(task.updated_at || task.created_at);
    return Number.isFinite(ts) && ts >= sevenDaysAgo;
  });
  const finishedRecent = recentTasks.filter((task) =>
    ["delivered", "accepted", "failed", "interrupted", "returned"].includes(task.status),
  );
  const succeededRecent = finishedRecent.filter((task) => task.status === "delivered" || task.status === "accepted");
  const successRate =
    finishedRecent.length > 0
      ? `${Math.round((succeededRecent.length / finishedRecent.length) * 100)}%`
      : t("team.unknown");
  const providerCost = team.data?.agents
    .filter((entry) => connection && entry.provider === connection.provider)
    .map((entry) => measurement(entry.cost_usd))
    .filter((val): val is number => val !== null);
  const totalCost =
    providerCost && providerCost.length > 0
      ? new Intl.NumberFormat(i18n.language, { style: "currency", currency: "USD" }).format(
          providerCost.reduce((sum, val) => sum + val, 0),
        )
      : t("team.unknown");

  const skillMap = new Map(
    (skillsLibrary.data?.skills ?? []).flatMap((skill) => [
      [skill.slug, skill],
      [skill.id, skill],
    ]),
  );
  const attachedSkills = agent.skills ?? [];
  const versions = history.data?.versions ?? [];
  return (
    <>
      <PageHead
        title={agent.name}
        actions={
          <>
            <a className="button" href={destinationHref("chat", threads?.[0]?.id ?? EMPLOYEE_CHAT_PATH + agent.id)}>
              {t("teamAgents.openChat")}
            </a>
            {work.data?.available && (
              <a className="button primary" href={destinationHref("agent-work", "new/agent/" + agent.id)}>
                {t("agentWork.assign")}
              </a>
            )}
          </>
        }
      />
      <div className="page-body team-agent-detail">
        <div className="team-agent-detail-body">
          {agent.description && (
            <div className="team-agent-identity">
              <TeamAgentAvatar avatar={agent.avatar} name={agent.name} />
              <p>{agent.description}</p>
            </div>
          )}
          <section aria-labelledby="agent-detail-activity">
            <h3 id="agent-detail-activity">{t("teamAgents.workActivity")}</h3>
            <WorkspaceActivityList
              activity={activity}
              agents={new Map([[agent.id, agent]])}
              selectedFilter={filter}
              onFilter={setFilter}
              loading={work.isPending || chats.isPending}
              unavailable={work.isError || chats.isError}
              onOpenProof={onOpenProof}
              onOpenThread={(thread) => (window.location.hash = destinationHref("chat", thread.id))}
            />
          </section>
          <section aria-labelledby="agent-detail-instructions">
            <header className="team-heading">
              <h3 id="agent-detail-instructions">{t("teamAgents.instructions")}</h3>
              <Button unstyled type="button" className="button" ref={editTrigger} onClick={() => setEditing(true)}>
                {t("teamAgents.edit")}
              </Button>
            </header>
            <p className="agent-instructions-text">{agent.instructions || t("teamAgents.instructionsEmpty")}</p>
            {notice && (
              <p className="team-agent-feedback" role="status">
                {notice}
              </p>
            )}
            {versions.length > 0 && (
              <TechnicalDetails summary={t("teamSkills.agentDetail.instructionHistory", { count: versions.length })}>
                <ul className="agent-history-list">
                  {versions.map((ver) => (
                    <li key={ver.revision} className="agent-history-item">
                      <div className="skills-meta">
                        <strong>{t("teamSkills.agentDetail.revisionLabel", { revision: ver.revision })}</strong>
                        {ver.saved_at ? <span>{timeText(i18n.language, ver.saved_at, true)}</span> : null}
                      </div>
                      <p className="agent-history-text">{ver.instructions || t("teamAgents.instructionsEmpty")}</p>
                    </li>
                  ))}
                </ul>
              </TechnicalDetails>
            )}
          </section>
          <section aria-labelledby="agent-detail-skills">
            <header className="team-heading">
              <h3 id="agent-detail-skills">{t("teamSkills.agentDetail.skillsHeading")}</h3>
              <a className="skills-link" href={destinationHref("team", "skills")}>
                {t("teamSkills.agentDetail.openLibrary")}
              </a>
            </header>
            {attachedSkills.length > 0 ? (
              <div className="agent-skills-row">
                {attachedSkills.map((ref) => {
                  const found = skillMap.get(ref);
                  return (
                    <Badge key={ref} tone={found ? "accent" : "neutral"}>
                      {found ? found.name : ref}
                    </Badge>
                  );
                })}
              </div>
            ) : (
              <p className="skills-meta">{t("teamSkills.agentDetail.noSkills")}</p>
            )}
          </section>
        </div>
        <aside aria-label={t("teamAgents.connection")}>
          <dl>
            <dt>{t("teamAgents.connection")}</dt>
            <dd>
              <a href={destinationHref("team", "models")}>
                {connection ? connectionChoiceLabel(t, connection) : t("team.pages.models")}
              </a>
            </dd>
            <dt>{t("team.connectionStatus")}</dt>
            <dd>{connectionStatus}</dd>
            <dt>{t("teamSkills.agentDetail.runs7d")}</dt>
            <dd>{recentTasks.length}</dd>
            <dt>{t("teamSkills.agentDetail.successRate7d")}</dt>
            <dd>{successRate}</dd>
            <dt>{t("teamSkills.agentDetail.recordedCost")}</dt>
            <dd>{totalCost}</dd>
          </dl>
          <a href={destinationHref("team", "runtimes")}>{t("team.pages.runtimes")}</a>
        </aside>
      </div>
      {editing && (
        <TeamAgentWizard
          session={session}
          initial={agent}
          initialStep="details"
          onClose={() => {
            setEditing(false);
            editTrigger.current?.focus();
          }}
          onSaved={(saved) => setNotice(t("teamAgents.saved", { name: saved.name }))}
        />
      )}
    </>
  );
}
