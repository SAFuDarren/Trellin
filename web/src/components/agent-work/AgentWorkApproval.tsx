// SPDX-License-Identifier: Apache-2.0
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { AgentWorkPreview } from "../../api/agentWork";
import { Button } from "../../ui/Button";
import { desktopProjectName } from "../../workbench/desktop";
import { harnessName } from "../../workbench/text";
import { projectLabel, useDesktopProjectList } from "../SidebarProjects";
import { TechnicalDetails } from "../TechnicalDetails";
import { OutgoingMessage } from "./AgentWorkMessage";

export function AgentWorkApproval({
  approval,
  checkout,
  generation,
  pending,
  onBack,
  onStart,
}: {
  approval: AgentWorkPreview;
  checkout?: string | null;
  generation?: number;
  pending: boolean;
  onBack: () => void;
  onStart: () => Promise<void>;
}) {
  const { t } = useTranslation();
  const [approved, setApproved] = useState(false);
  const projects = useDesktopProjectList();
  const active = projects.data?.projects.find((project) => project.id.toLowerCase() === projects.data?.activeId);
  const projectName = (active && projectLabel(t, active)) ?? desktopProjectName() ?? t("projects.current");
  return (
    <form
      className="project-entry-form"
      onSubmit={(event) => {
        event.preventDefault();
        if (approved && !pending) void onStart();
      }}
    >
      <h3>{t(generation ? "agentWork.retryPreview" : "agentWork.preview")}</h3>
      <dl className="facts">
        <dt>{t("agentWork.project")}</dt>
        <dd>{projectName}</dd>
        <dt>{t("agentWork.agent")}</dt>
        <dd>{approval.agent_name}</dd>
        <dt>{t("reviewContent.destination")}</dt>
        <dd>{t(approval.external ? "reviewContent.external" : "reviewContent.private")}</dd>
        <dt>{t("agentWork.runtime")}</dt>
        <dd>
          {harnessName(approval.provider)} · {approval.model}
        </dd>
        {generation && (
          <>
            <dt>{t("agentWork.attempt")}</dt>
            <dd>{generation}</dd>
          </>
        )}
        <dt>{t("agentWork.tools")}</dt>
        <dd>
          {approval.tools.length
            ? approval.tools.map((tool) => t(`agentWork.tool.${tool}`, { defaultValue: tool })).join(", ")
            : t("agentWork.noTools")}
        </dd>
        {approval.limits && (
          <>
            <dt>{t("agentWork.timeLimit")}</dt>
            <dd>{t("agentWork.seconds", { count: approval.limits.wall_seconds })}</dd>
            {approval.limits.output_token_limit_enforced && (
              <>
                <dt>{t("agentWork.outputTokens")}</dt>
                <dd>{approval.limits.max_output_tokens.toLocaleString()}</dd>
              </>
            )}
          </>
        )}
      </dl>
      <TechnicalDetails>
        <dl className="facts">
          <dt>{t("reviewContent.workspace")}</dt>
          <dd className="mono">{approval.workspace_id}</dd>
          {checkout && (
            <>
              <dt>{t("agentWork.checkout")}</dt>
              <dd className="mono">{checkout}</dd>
            </>
          )}
          {approval.base_revision && (
            <>
              <dt>{t("agentWork.baseRevision")}</dt>
              <dd className="mono">{approval.base_revision}</dd>
            </>
          )}
          {approval.predecessor_sha256 && (
            <>
              <dt>{t("agentWork.inputDigest")}</dt>
              <dd className="mono">{approval.predecessor_sha256}</dd>
            </>
          )}
        </dl>
      </TechnicalDetails>
      <h4>{t("agentWork.outgoing")}</h4>
      <OutgoingMessage outgoing={approval.outgoing} />
      <label className="project-entry-check">
        <input
          type="checkbox"
          required
          checked={approved}
          disabled={pending}
          onChange={(event) => setApproved(event.target.checked)}
        />
        {t(approval.external ? "agentWork.authorizeExternal" : "agentWork.authorizeLocal")}
      </label>
      <div className="project-entry-buttons">
        <Button unstyled className="button" disabled={pending} onClick={onBack}>
          {t(generation ? "common.cancel" : "agentWork.back")}
        </Button>
        <Button unstyled type="submit" className="button primary" disabled={pending || !approved}>
          {t(pending ? "common.loading" : generation ? "agentWork.startRetry" : "agentWork.start")}
        </Button>
      </div>
    </form>
  );
}
