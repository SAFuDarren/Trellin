import { Button } from "../ui/Button";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useResearchOffers } from "../api/squadRuns";
import { newResearchIssueHref, researchIssueHref } from "../shell/route";
import { Chevron } from "./Icons";

export function ClaimResearchIssues({
  session,
  workspace,
  claim,
}: {
  session: string;
  workspace: string;
  claim: string;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const offers = useResearchOffers(session, open ? workspace : undefined);
  const linked = offers.data?.items.filter(({ direction }) => direction.claim_id === claim) ?? [];

  return (
    <details className="inspector-disclosure" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>
        <Chevron />
        {t("spaces.entries.researchIssues")}
      </summary>
      {open && (
        <div className="squad-stack">
          {offers.isPending ? (
            <p role="status">{t("common.loading")}</p>
          ) : offers.isError ? (
            <Button unstyled className="button" type="button" onClick={() => void offers.refetch()}>
              {t("teamAgents.retry")}
            </Button>
          ) : linked.length ? (
            <ul>
              {linked.map(({ id, direction }) => (
                <li key={id}>
                  <a href={researchIssueHref(id)}>{direction.title}</a>
                </li>
              ))}
            </ul>
          ) : (
            <p>{t("squadRun.noIssues")}</p>
          )}
          <div>
            <a className="button" href={newResearchIssueHref(claim)}>
              {t("researchIssueCreate.new")}
            </a>
          </div>
        </div>
      )}
    </details>
  );
}
