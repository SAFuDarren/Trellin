import { useCallback } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { useProjectCanvasClaims } from "../api/projectCanvas";
import { useTranslation } from "react-i18next";
import { useInbox, useLearningGraph } from "../api/sections";
import {
  offerRunsKey,
  researchIssuesKey,
  runActive,
  squadRunKey,
  useOfferRuns,
  useResearchOffer,
  useResearchOffers,
  useSquadRun,
  type ResearchOffer,
  type SquadRun,
} from "../api/squadRuns";
import { workspaceId } from "../api/workspaceEvents";
import { OfferRecovery, ResearchIssueOfferForm } from "../components/ProofNoteOffer";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { InputPins, OfferDirection, SquadRunApproval, squadRunError } from "../components/SquadRunApproval";
import { SquadRunTimeline } from "../components/SquadRunTimeline";
import { squadRunHref } from "../shell/route";
import { timeText } from "../workbench/text";
import "../styles/agent-work.css";
import "../components/squad-runs.css";

const BASE = "#agent-work/research-issues";
const NEW = `${BASE}/new`;
const offerHref = (id: string) => `${BASE}/offer/${encodeURIComponent(id)}`;

function RunRead({ session, id }: { session: string; id: string }) {
  const { t } = useTranslation();
  const detail = useSquadRun(session, id);
  return (
    <>
      <PageHead
        title={detail.data?.scopes.executor.title ?? t("squadRun.run")}
        actions={
          <a className="button" href={BASE}>
            {t("squadRun.back")}
          </a>
        }
      />
      <div className="agent-work-scroll">
        {detail.isPending ? (
          <Empty>{t("common.loading")}</Empty>
        ) : detail.isError ? (
          <p className="page-body" role="alert">
            {squadRunError(t, detail.error, "run_failed")}
          </p>
        ) : (
          <SquadRunTimeline session={session} run={detail.data} />
        )}
      </div>
    </>
  );
}

function OfferWork({
  session,
  workspace,
  offer,
  onOpenClaim,
}: {
  session: string;
  workspace: string;
  offer: ResearchOffer;
  onOpenClaim: (id: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const runs = useOfferRuns(session, offer.id);
  const queries = useQueryClient();
  const running = runs.data?.runs.find(runActive);
  const { claim_id: claim, proof_note: note } = offer.direction;
  const goalBound = claim && (!note || (note.claim_id === claim && note.node_id === "goal:" + claim));
  const graph = useLearningGraph(
    session,
    workspace,
    goalBound && !running && offer.input_status === "ready" ? claim : null,
  );
  const scope = graph.data?.claim.id === claim ? graph.data?.claim.premise_review : undefined;

  function approved(run: SquadRun) {
    queries.setQueryData(squadRunKey(session, run.id), run);
    void queries.invalidateQueries({ queryKey: offerRunsKey(session, offer.id) });
    if (window.location.hash === offerHref(offer.id)) window.location.hash = squadRunHref(run.id);
  }

  return (
    <>
      <PageHead
        title={offer.direction.title}
        actions={
          <a className="button" href={BASE}>
            {t("squadRun.back")}
          </a>
        }
      />
      <div className="agent-work-scroll">
        <div className="page-body agent-work-body squad-stack">
          <section className="agent-work-section squad-stack" aria-label={t("squadRun.issue")}>
            <OfferDirection direction={offer.direction} />
            {claim && (
              <div className="project-entry-buttons">
                <button type="button" className="button" onClick={() => onOpenClaim(claim)}>
                  {t("researchIssueCreate.locateClaim")}
                </button>
              </div>
            )}
            <p>{t(`squadRun.inputStatus.${offer.input_status}`)}</p>
            {offer.inputs.length > 0 && <InputPins pins={offer.inputs} />}
          </section>
          {runs.isPending ? (
            <p role="status">{t("common.loading")}</p>
          ) : runs.isError ? (
            <div className="project-entry-buttons">
              <p role="alert">{squadRunError(t, runs.error, "run_failed")}</p>
              <button type="button" className="button" onClick={() => void runs.refetch()}>
                {t("teamAgents.retry")}
              </button>
            </div>
          ) : !runs.data.available ? (
            <p>{t("squadRun.errors.upgrade")}</p>
          ) : running ? (
            <div className="project-entry-buttons">
              <a className="button primary" href={squadRunHref(running.id)}>
                {t("squadRun.openActive")}
              </a>
            </div>
          ) : (
            <SquadRunApproval
              session={session}
              workspace={workspace}
              offer={offer.id}
              hasInputs={offer.inputs.length > 0}
              goal={
                claim && scope?.available && !graph.isError
                  ? { claim_id: claim, frame_sha256: scope.frame_sha256, ...scope.target }
                  : undefined
              }
              onApproved={approved}
            />
          )}
          {runs.data?.runs.length ? (
            <section className="agent-work-section squad-stack" aria-label={t("squadRun.recentRuns")}>
              <h3>{t("squadRun.recentRuns")}</h3>
              <ul className="agent-work-list">
                {runs.data.runs.map((run) => (
                  <li key={run.id}>
                    <a href={squadRunHref(run.id)}>
                      <strong>{run.plan.squad.name}</strong>
                      <span>{t(`squadRun.states.${run.state}`)}</span>
                      <time dateTime={run.created_at}>{timeText(i18n.language, run.created_at, true)}</time>
                    </a>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}
        </div>
      </div>
    </>
  );
}

function NewIssue({ session, workspace }: { session: string; workspace: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const claims = useProjectCanvasClaims(session, true);
  const selectable = (claims.data?.claims ?? []).filter(
    ({ status }) => status !== "archived" && status !== "superseded",
  );
  const recorded = useCallback(
    (id: string) => {
      void queryClient.invalidateQueries({ queryKey: researchIssuesKey(session) });
      if (window.location.hash === NEW) window.location.hash = offerHref(id);
    },
    [queryClient, session],
  );
  return (
    <>
      <PageHead title={t("researchIssueCreate.new")} />
      <div className="agent-work-scroll">
        <div className="page-body agent-work-body squad-stack">
          {claims.isError && (
            <p role="status">
              {t("researchIssueCreate.claimsUnavailable")}{" "}
              <button type="button" className="button" onClick={() => void claims.refetch()}>
                {t("teamAgents.retry")}
              </button>
            </p>
          )}
          <OfferRecovery session={session} workspace={workspace} />
          <ResearchIssueOfferForm
            session={session}
            workspace={workspace}
            source={{
              kind: "inline",
              claims: selectable,
              onCancel: () => {
                window.location.hash = BASE;
              },
              onRecorded: recorded,
            }}
          />
        </div>
      </div>
    </>
  );
}

function OffersRead({
  session,
  id,
  creating = false,
  onOpenClaim,
}: {
  session: string;
  id?: string;
  creating?: boolean;
  onOpenClaim: (id: string) => void;
}) {
  const { t } = useTranslation();
  const inbox = useInbox(session);
  const candidate =
    inbox.data?.workspace_events?.workspace_id ??
    inbox.data?.review_identity?.workspace_id ??
    inbox.data?.clarification_review?.workspace_id;
  const workspace = workspaceId(candidate) ? candidate : undefined;
  const offers = useResearchOffers(session, creating || id ? undefined : workspace);
  const detail = useResearchOffer(session, workspace, id);
  const result = id ? detail : offers;
  const missingIssue = id && detail.error instanceof ApiError && detail.error.code === "research_issue.not_found";
  if (creating && workspace)
    return <NewIssue key={`${session}/${workspace}`} session={session} workspace={workspace} />;
  const selected = detail.data;
  if (!detail.isError && selected && workspace)
    return (
      <OfferWork
        key={session + workspace + selected.id}
        session={session}
        workspace={workspace}
        offer={selected}
        onOpenClaim={onOpenClaim}
      />
    );
  return (
    <>
      <PageHead
        title={t("spaces.entries.researchIssues")}
        actions={
          workspace &&
          !id && (
            <a href={NEW} className="button primary">
              {t("researchIssueCreate.new")}
            </a>
          )
        }
      />
      <div className="agent-work-scroll">
        {workspace && !id && <OfferRecovery key={workspace} session={session} workspace={workspace} />}
        {inbox.isPending || (workspace && result.isPending) ? (
          <Empty>{t("common.loading")}</Empty>
        ) : missingIssue ? (
          <div className="page-body squad-stack">
            <p role="alert">{t("squadRun.issueUnavailable")}</p>
            <a className="button" href={BASE}>
              {t("squadRun.back")}
            </a>
          </div>
        ) : !workspace || result.isError ? (
          <div className="page-body project-entry-buttons">
            <p role="alert">
              {!workspace && !inbox.isError
                ? t("squadRun.errors.identity")
                : squadRunError(t, result.error, "issues_failed")}
            </p>
            <button
              type="button"
              className="button"
              onClick={() => void (workspace ? result.refetch() : inbox.refetch())}
            >
              {t("teamAgents.retry")}
            </button>
          </div>
        ) : offers.data?.items.length ? (
          <div className="page-body agent-work-body">
            <ul className="agent-work-list" aria-label={t("spaces.entries.researchIssues")}>
              {offers.data.items.map((offer) => (
                <li key={offer.id}>
                  <a href={offerHref(offer.id)}>
                    <strong>{offer.direction.title}</strong>
                    <span>{t(`squadRun.inputStatus.${offer.input_status}`)}</span>
                  </a>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <Empty>{t("squadRun.noIssues")}</Empty>
        )}
      </div>
    </>
  );
}

export function ResearchIssuesPage({
  session,
  sub,
  onOpenClaim,
}: {
  session: string;
  sub: string;
  onOpenClaim: (id: string) => void;
}) {
  const { t } = useTranslation();
  const [, view, id, ...extra] = sub.split("/");
  return (
    <SectionLayout space="work" title={t("spaces.entries.researchIssues")} groups={[]}>
      <div className="agent-work-view">
        {!view ? (
          <OffersRead key={session} session={session} onOpenClaim={onOpenClaim} />
        ) : view === "new" && !id && !extra.length ? (
          <OffersRead key={session + "/new"} session={session} creating onOpenClaim={onOpenClaim} />
        ) : !workspaceId(id) || extra.length || (view !== "offer" && view !== "run") ? (
          <>
            <PageHead
              title={t("spaces.entries.researchIssues")}
              actions={
                <a className="button" href={BASE}>
                  {t("squadRun.back")}
                </a>
              }
            />
            <Empty>{t("squadRun.issueUnavailable")}</Empty>
          </>
        ) : view === "run" ? (
          <RunRead key={`${session}/${id}`} session={session} id={id} />
        ) : (
          <OffersRead key={`${session}/${id}`} session={session} id={id} onOpenClaim={onOpenClaim} />
        )}
      </div>
    </SectionLayout>
  );
}
