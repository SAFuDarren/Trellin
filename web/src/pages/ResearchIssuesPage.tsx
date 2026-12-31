import { Button } from "../ui/Button";
import { useCallback, useRef, type RefObject } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ApiError } from "../api/client";
import { useAutoAssignment } from "../api/autoAssignment";
import { linkOfferToIdea, projectCanvasIdeasKey, useProjectCanvasClaims } from "../api/projectCanvas";
import { useTranslation } from "react-i18next";
import { useInbox, useLearningGraph } from "../api/sections";
import {
  researchIssuesKey,
  runActive,
  squadRunKey,
  squadRunsKey,
  useOfferRuns,
  useResearchOffer,
  useResearchOffers,
  useSquadRun,
  type ResearchOffer,
  type SquadRun,
} from "../api/squadRuns";
import { workspaceId } from "../api/workspaceEvents";
import { useTeamSquads } from "../api/teamSquads";
import { LinkedIdeas } from "../components/LinkedIdeas";
import { OfferRecovery, ResearchIssueOfferForm } from "../components/ProofNoteOffer";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { InputPins, OfferDirection, SquadRunApproval, squadRunError } from "../components/SquadRunApproval";
import {
  ResearchIssueBoard,
  ownerOf,
  shortId,
  statusOf,
  type ResearchBoardMemory,
} from "../components/ResearchIssueBoard";
import { WorkAutoAssignment } from "../components/WorkAutoAssignment";
import { SquadRunTimeline } from "../components/SquadRunTimeline";
import { SourceWorkspaceBar } from "../components/SourceWorkspaceBar";
import { TechnicalDetails } from "../components/TechnicalDetails";
import {
  RESEARCH_ISSUES_HREF as BASE,
  newResearchIssueHref,
  researchIssueHref as offerHref,
  squadRunHref,
  useIssueIdea,
} from "../shell/route";
import { timeText } from "../workbench/text";
import "../styles/agent-work.css";
import "../components/squad-runs.css";

function RunRead({ session, id }: { session: string; id: string }) {
  const { t } = useTranslation();
  const detail = useSquadRun(session, id);
  return (
    <>
      <PageHead
        title={detail.data?.scopes.executor.title ?? t("squadRun.run")}
        actions={
          <a className="button" href={detail.data ? offerHref(detail.data.offer_id) : BASE}>
            {t(detail.data ? "researchIssueBoard.backToIssue" : "squadRun.back")}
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
  showLinkedIdeas,
  onOpenClaim,
}: {
  session: string;
  workspace: string;
  offer: ResearchOffer;
  showLinkedIdeas: boolean;
  onOpenClaim: (id: string) => void;
}) {
  const { t, i18n } = useTranslation();
  const runs = useOfferRuns(session, offer.id);
  const queries = useQueryClient();
  const running = runs.data?.runs.find(runActive);
  const latest = runs.data?.runs[0];
  const auto = useAutoAssignment(session, offer.id);
  const authorization = auto.isSuccess ? auto.data.authorizations[0] : undefined;
  const autoPending = authorization?.state === "pending";
  const status = statusOf(offer, latest, !auto.isSuccess || !runs.isSuccess || !runs.data.available, autoPending);
  const owner = ownerOf(latest);
  const { claim_id: claim, proof_note: note } = offer.direction;
  const claims = useProjectCanvasClaims(session, Boolean(claim));
  const claimTitle = claims.data?.claims.find(({ id }) => id === claim)?.title;
  const goalBound = claim && (!note || (note.claim_id === claim && note.node_id === "goal:" + claim));
  const graph = useLearningGraph(
    session,
    workspace,
    goalBound && !running && offer.input_status === "ready" ? claim : null,
  );
  const scope = graph.data?.claim.id === claim ? graph.data?.claim.premise_review : undefined;

  function approved(run: SquadRun) {
    queries.setQueryData(squadRunKey(session, run.id), run);
    void queries.invalidateQueries({ queryKey: squadRunsKey(session) });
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
      <SourceWorkspaceBar session={session} workspace={workspace} />
      <div className="agent-work-scroll">
        <div className="page-body research-issue-detail">
          <aside className="research-issue-properties">
            <details>
              <summary>{t("researchIssueBoard.properties")}</summary>
              <dl className="squad-facts">
                <dt>{t("researchIssueBoard.statusLabel")}</dt>
                <dd>{t("researchIssueBoard.status." + status)}</dd>
                <dt>{t("researchIssueBoard.owner")}</dt>
                <dd>{owner?.agent_name ?? t("researchIssueBoard.unassigned")}</dd>
                <dt>{t("researchIssueBoard.claim")}</dt>
                <dd>{claimTitle || t(claim ? "researchIssueBoard.linkedClaim" : "researchIssueBoard.projectIssue")}</dd>
                <dt>{t("squadRun.issue")}</dt>
                <dd>{shortId(offer.id)}</dd>
              </dl>
              <TechnicalDetails>
                <code>{offer.id}</code>
              </TechnicalDetails>
            </details>
          </aside>
          <div className="research-issue-main squad-stack">
            <section className="agent-work-section squad-stack" aria-label={t("squadRun.issue")}>
              <OfferDirection direction={offer.direction} />
              {claim && (
                <div className="project-entry-buttons">
                  <Button unstyled type="button" className="button" onClick={() => onOpenClaim(claim)}>
                    {t("researchIssueCreate.locateClaim")}
                  </Button>
                </div>
              )}
              <p>{t(`squadRun.inputStatus.${offer.input_status}`)}</p>
              {offer.inputs.length > 0 && <InputPins pins={offer.inputs} />}
            </section>
            {showLinkedIdeas && <LinkedIdeas session={session} workspace={workspace} offer={offer.id} />}
            {auto.isSuccess &&
              auto.data.available &&
              (autoPending || (runs.isSuccess && runs.data.available && !running)) && (
                <WorkAutoAssignment session={session} offer={offer} latest={authorization} />
              )}
            {auto.isError && (
              <div className="project-entry-buttons">
                <p role="alert">{t("autoAssignment.loadFailed")}</p>
                <Button
                  unstyled
                  type="button"
                  className="button"
                  disabled={auto.isFetching}
                  onClick={() => void auto.refetch()}
                >
                  {t("teamAgents.retry")}
                </Button>
              </div>
            )}
            {runs.isPending ? (
              <p role="status">{t("common.loading")}</p>
            ) : runs.isError ? (
              <div className="project-entry-buttons">
                <p role="alert">{squadRunError(t, runs.error, "run_failed")}</p>
                <Button unstyled type="button" className="button" onClick={() => void runs.refetch()}>
                  {t("teamAgents.retry")}
                </Button>
              </div>
            ) : !runs.data.available ? (
              <p>{t("squadRun.errors.upgrade")}</p>
            ) : running ? (
              <div className="project-entry-buttons">
                <a className="button primary" href={squadRunHref(running.id)}>
                  {t("squadRun.openActive")}
                </a>
              </div>
            ) : auto.isPending ? (
              <p role="status">{t("common.loading")}</p>
            ) : auto.isSuccess && !autoPending ? (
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
            ) : null}
            {latest && (
              <section className="agent-work-section squad-stack" aria-label={t("researchIssueBoard.activity")}>
                <h3>{t("researchIssueBoard.activity")}</h3>
                <SquadRunTimeline session={session} run={latest} />
              </section>
            )}
            {runs.data && runs.data.runs.length > 1 ? (
              <section className="agent-work-section squad-stack" aria-label={t("squadRun.recentRuns")}>
                <h3>{t("squadRun.recentRuns")}</h3>
                <ul className="agent-work-list">
                  {runs.data.runs.slice(1).map((run) => (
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
      </div>
    </>
  );
}

function NewIssue({ session, workspace, claim }: { session: string; workspace: string; claim?: string }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const claims = useProjectCanvasClaims(session, true);
  const squads = useTeamSquads(session);
  const proposerSquads = (squads.data?.squads ?? []).filter((item) => Boolean(item.proposer_id));
  const selectable = (claims.data?.claims ?? []).filter(
    ({ status }) => status !== "archived" && status !== "superseded",
  );
  const origin = useIssueIdea(workspace);
  const openRecorded = useCallback(
    (id: string) => {
      if (window.location.hash === newResearchIssueHref(claim)) window.location.hash = offerHref(id);
    },
    [claim],
  );
  const { mutate, isPending, isError, variables } = useMutation({
    mutationFn: async ({ idea, issue }: { idea: string; issue: string }) => {
      const result = await linkOfferToIdea(session, idea, issue);
      if (result.idea?.id !== idea || !result.idea.linked_offer_ids?.includes(issue)) {
        throw new Error("Unconfirmed idea link");
      }
    },
    onSettled: () => {
      void queryClient.invalidateQueries({ queryKey: projectCanvasIdeasKey(session) });
    },
  });
  const link = useCallback(
    (pair: { idea: string; issue: string }) => {
      // Only redirect a still-mounted draft. Retrying reuses the original receipt.
      mutate(pair, { onSuccess: () => openRecorded(pair.issue) });
    },
    [mutate, openRecorded],
  );
  const recorded = useCallback(
    (id: string) => {
      void queryClient.invalidateQueries({ queryKey: researchIssuesKey(session) });
      if (origin) link({ idea: origin, issue: id });
      else openRecorded(id);
    },
    [queryClient, session, origin, link, openRecorded],
  );
  return (
    <>
      <PageHead title={t("researchIssueCreate.new")} />
      <div className="agent-work-scroll">
        <div className="page-body agent-work-body squad-stack">
          {claims.isError && (
            <p role="status">
              {t("researchIssueCreate.claimsUnavailable")}{" "}
              <Button unstyled type="button" className="button" onClick={() => void claims.refetch()}>
                {t("teamAgents.retry")}
              </Button>
            </p>
          )}
          <OfferRecovery session={session} workspace={workspace} />
          <ResearchIssueOfferForm
            session={session}
            workspace={workspace}
            source={{
              kind: "inline",
              claims: selectable,
              initialClaim: claim,
              proposerSquads,
              onCancel: () => {
                window.location.hash = BASE;
              },
              onRecorded: recorded,
            }}
          />
          {isPending && <p role="status">{t("researchIssueCreate.linkingIdea")}</p>}
          {isError && (
            <div className="project-entry-buttons">
              <p role="alert">{t("researchIssueCreate.ideaLinkFailed")}</p>
              <Button unstyled className="button" type="button" onClick={() => link(variables)}>
                {t("researchIssueCreate.retryIdeaLink")}
              </Button>
            </div>
          )}
        </div>
      </div>
    </>
  );
}

function OffersRead({
  session,
  id,
  creating = false,
  claim,
  boardMemory,
  onOpenClaim,
}: {
  session: string;
  id?: string;
  creating?: boolean;
  claim?: string;
  boardMemory: RefObject<ResearchBoardMemory | undefined>;
  onOpenClaim: (id: string) => void;
}) {
  const { t } = useTranslation();
  const inbox = useInbox(session);
  const scroll = useRef<HTMLDivElement>(null);
  const identities = [
    inbox.data?.workspace_events?.workspace_id,
    inbox.data?.review_identity?.workspace_id,
    inbox.data?.clarification_review?.workspace_id,
  ];
  const candidate = identities.find((value) => value != null);
  const workspace = workspaceId(candidate) ? candidate : undefined;
  const currentWorkspace =
    inbox.isSuccess && inbox.isFetchedAfterMount && identities.every((value) => value == null || value === workspace);
  const offers = useResearchOffers(session, creating || id ? undefined : workspace);
  const detail = useResearchOffer(session, workspace, id);
  const result = id ? detail : offers;
  const missingIssue = id && detail.error instanceof ApiError && detail.error.code === "research_issue.not_found";
  if (creating && workspace)
    return (
      <NewIssue key={`${session}/${workspace}/${claim ?? ""}`} session={session} workspace={workspace} claim={claim} />
    );
  const selected = detail.data;
  if (!detail.isError && selected && workspace)
    return (
      <OfferWork
        key={session + workspace + selected.id}
        session={session}
        workspace={workspace}
        offer={selected}
        showLinkedIdeas={currentWorkspace && detail.isFetchedAfterMount && selected.id === id}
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
            <a href={newResearchIssueHref()} className="button primary">
              {t("researchIssueCreate.new")}
            </a>
          )
        }
      />
      {workspace && !id && <SourceWorkspaceBar session={session} workspace={workspace} />}
      <div className="agent-work-scroll" ref={scroll}>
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
            <Button
              unstyled
              type="button"
              className="button"
              onClick={() => void (workspace ? result.refetch() : inbox.refetch())}
            >
              {t("teamAgents.retry")}
            </Button>
          </div>
        ) : !id && offers.data ? (
          <ResearchIssueBoard
            key={workspace}
            session={session}
            workspace={workspace}
            offers={offers.data.items}
            href={offerHref}
            memory={boardMemory}
            scroll={scroll}
          />
        ) : null}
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
  const boardMemory = useRef<ResearchBoardMemory>(undefined);
  return (
    <SectionLayout space="work" title={t("spaces.entries.researchIssues")} groups={[]}>
      <div className="agent-work-view">
        {!view ? (
          <OffersRead key={session} session={session} boardMemory={boardMemory} onOpenClaim={onOpenClaim} />
        ) : view === "new" && (!id || workspaceId(id)) && !extra.length ? (
          <OffersRead
            key={session + "/new/" + (id ?? "")}
            session={session}
            creating
            claim={id}
            boardMemory={boardMemory}
            onOpenClaim={onOpenClaim}
          />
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
          <OffersRead
            key={`${session}/${id}`}
            session={session}
            id={id}
            boardMemory={boardMemory}
            onOpenClaim={onOpenClaim}
          />
        )}
      </div>
    </SectionLayout>
  );
}
