import { useEffect, useRef, useState, type RefObject } from "react";
import { useTranslation } from "react-i18next";
import { useAutoAssignment } from "../api/autoAssignment";
import { useProjectCanvasClaims } from "../api/projectCanvas";
import { runActive, useResearchBoardRuns, type ResearchOffer, type SquadRun } from "../api/squadRuns";
import { Picker } from "./FloatingControls";
import { Empty } from "./SectionLayout";
import { squadRunError } from "./SquadRunApproval";
import { WorkStatusColumn } from "./WorkDisplay";

const statuses = ["backlog", "todo", "active", "review", "blocked", "done", "unavailable"] as const;
type Status = (typeof statuses)[number];
const tones: Record<Status, "ok" | "bad" | "warn" | "live" | "none"> = {
  backlog: "none",
  todo: "none",
  active: "live",
  review: "warn",
  blocked: "bad",
  done: "ok",
  unavailable: "none",
};
type Filters = { view: "all" | "decision" | "active" | "review"; owner: string; claim: string };
const defaults: Filters = { view: "all", owner: "", claim: "" };
const needsHumanDecision = (status: Status) => status === "backlog" || status === "blocked" || status === "done";
export type ResearchBoardMemory = {
  workspace: string;
  filters: Filters;
  position?: { id: string; top: number; left: number };
};

export function statusOf(
  offer: ResearchOffer,
  run: SquadRun | undefined,
  historyIncomplete: boolean,
  pending = false,
): Status {
  if (pending && (!run || !runActive(run))) return offer.input_status === "ready" ? "todo" : "blocked";
  if (!run) {
    if (historyIncomplete) return "unavailable";
    return offer.input_status === "ready" ? "backlog" : "blocked";
  }
  if (!run.progress.archived && offer.input_status !== "ready") return "blocked";
  if (run.state === "completed" && run.outcome === "passed") return "done";
  if (run.progress.archived) return "unavailable";
  if (run.state === "blocked" || run.progress.blocker) return "blocked";
  if (run.stage === "review" || run.stage === "review-rework") return "review";
  if (run.state === "ready" && run.stage === "execute") return "todo";
  return run.state === "running" || run.state === "ready" ? "active" : "blocked";
}

export function ownerOf(run: SquadRun | undefined) {
  if (!run || run.progress.archived) return;
  const id = run.progress.responsible_agent_id;
  return Object.values(run.scopes).find((scope) => scope.agent_id === id);
}

export const shortId = (id: string) => id.slice(-8).toUpperCase();

export function ResearchIssueBoard({
  session,
  workspace,
  offers,
  href,
  memory,
  scroll,
}: {
  session: string;
  workspace: string;
  offers: readonly ResearchOffer[];
  href: (id: string) => string;
  memory: RefObject<ResearchBoardMemory | undefined>;
  scroll: RefObject<HTMLDivElement | null>;
}) {
  const { t } = useTranslation();
  const [filters, setFilters] = useState(() =>
    memory.current?.workspace === workspace ? memory.current.filters : defaults,
  );
  const runs = useResearchBoardRuns(session, offers.length > 0);
  const auto = useAutoAssignment(session, undefined, offers.length > 0);
  // A failed refresh can retain old authorizations in the query cache.
  const waiting = new Set(
    auto.isSuccess
      ? auto.data.authorizations.filter(({ state }) => state === "pending").map(({ offer_id }) => offer_id)
      : [],
  );
  const claims = useProjectCanvasClaims(
    session,
    offers.some((offer) => offer.direction.claim_id !== null),
  );
  const strip = useRef<HTMLDivElement>(null);
  const recent = new Map<string, SquadRun>();
  for (const run of runs.data?.runs ?? []) {
    if ((run.workspace_id === workspace || run.progress.archived) && !recent.has(run.offer_id))
      recent.set(run.offer_id, run);
  }
  const historyIncomplete = !auto.isSuccess || !runs.data?.available || runs.isError || runs.data.runs.length >= 100;
  const claimTitles = new Map((claims.data?.claims ?? []).map(({ id, title }) => [id, title]));
  const cards = offers.map((offer) => {
    const previous = recent.get(offer.id);
    const pending = waiting.has(offer.id) && (!previous || !runActive(previous));
    const run = pending ? undefined : previous;
    const claim = offer.direction.claim_id;
    return {
      offer,
      run,
      claim,
      claimTitle: claim
        ? claimTitles.get(claim) || t("researchIssueBoard.linkedClaim")
        : t("researchIssueBoard.projectIssue"),
      pending,
      status: statusOf(offer, run, historyIncomplete, pending),
      owner: ownerOf(run),
    };
  });
  const owners = new Map(cards.flatMap(({ owner }) => (owner ? [[owner.agent_id, owner.agent_name] as const] : [])));
  const linkedClaims = new Map(cards.flatMap(({ claim, claimTitle }) => (claim ? [[claim, claimTitle] as const] : [])));
  const decisionCount = cards.filter(({ status }) => needsHumanDecision(status)).length;
  const visible = cards.filter(
    ({ status, owner, claim }) =>
      (filters.view === "all" ||
        (filters.view === "decision"
          ? needsHumanDecision(status)
          : filters.view === "active"
            ? status === "active" || status === "todo" || status === "review"
            : status === "review")) &&
      (!filters.owner || owner?.agent_id === filters.owner) &&
      (!filters.claim || (filters.claim === "project" ? !claim : filters.claim === claim)),
  );

  function change(delta: Partial<Filters>) {
    const next = { ...filters, ...delta };
    setFilters(next);
    memory.current = { workspace, filters: next };
    if (scroll.current) scroll.current.scrollTop = 0;
    if (strip.current) strip.current.scrollLeft = 0;
  }

  useEffect(() => {
    const saved = memory.current;
    if (
      saved?.workspace !== workspace ||
      !saved.position ||
      !strip.current ||
      !scroll.current ||
      runs.isPending ||
      auto.isPending
    )
      return;
    const { id, top, left } = saved.position;
    scroll.current.scrollTop = top;
    strip.current.scrollLeft = left;
    const link = strip.current.querySelector<HTMLAnchorElement>('[data-research-issue="' + CSS.escape(id) + '"]');
    (link ?? strip.current).focus({ preventScroll: true });
    memory.current = { workspace, filters: saved.filters };
  }, [workspace, memory, scroll, runs.isPending, auto.isPending]);

  const choices = (labels: Map<string, string>) =>
    [...labels].map(([id, name]) => ({
      id,
      label: [...labels.values()].filter((label) => label === name).length > 1 ? name + " · " + shortId(id) : name,
    }));
  const visibleStatuses = statuses.filter((value) =>
    value === "unavailable" || filters.view !== "all" ? visible.some(({ status }) => status === value) : true,
  );

  if (runs.isPending && offers.length) return <Empty>{t("common.loading")}</Empty>;
  return (
    <>
      <div className="research-issue-filters" aria-label={t("researchIssueBoard.filters")}>
        {(["all", "decision", "active", "review"] as const).map((view) => (
          <button
            type="button"
            className="button"
            key={view}
            aria-pressed={filters.view === view}
            onClick={() => change({ view })}
          >
            {view === "decision"
              ? decisionCount > 0
                ? t("researchIssueBoard.needsDecisionCount", { count: decisionCount })
                : t("researchIssueBoard.needsDecision")
              : t(
                  view === "all"
                    ? "researchIssueBoard.all"
                    : view === "active"
                      ? "researchIssueBoard.status.active"
                      : "researchIssueBoard.waiting",
                )}
          </button>
        ))}
        <Picker
          label={t("researchIssueBoard.claim")}
          trigger={
            linkedClaims.get(filters.claim) ??
            t(filters.claim === "project" ? "researchIssueBoard.projectIssue" : "researchIssueBoard.claim")
          }
          triggerClassName="button"
          searchLabel={t("researchIssueBoard.find")}
          emptyLabel={t("sidebar.noMatch")}
          value={filters.claim}
          groups={[
            {
              options: [
                { id: "", label: t("researchIssueBoard.anyClaim") },
                { id: "project", label: t("researchIssueBoard.projectIssue") },
                ...choices(linkedClaims),
              ],
            },
          ]}
          onSelect={(id) => change({ claim: id })}
        />
        <Picker
          label={t("researchIssueBoard.owner")}
          trigger={owners.get(filters.owner) ?? t("researchIssueBoard.owner")}
          triggerClassName="button"
          searchLabel={t("researchIssueBoard.find")}
          emptyLabel={t("sidebar.noMatch")}
          value={filters.owner}
          groups={[{ options: [{ id: "", label: t("researchIssueBoard.anyOwner") }, ...choices(owners)] }]}
          onSelect={(id) => change({ owner: id })}
        />
      </div>
      {runs.isError && (
        <div className="research-issue-filters" role="status">
          {t("researchIssueBoard.statusUnavailable")}
          <button type="button" className="button" onClick={() => void runs.refetch()}>
            {t("teamAgents.retry")}
          </button>
        </div>
      )}
      {offers.length > 0 && auto.isPending && <p role="status">{t("common.loading")}</p>}
      {offers.length > 0 && auto.isError && (
        <div className="research-issue-filters">
          <span role="alert">{t("autoAssignment.loadFailed")}</span>
          <button type="button" className="button" disabled={auto.isFetching} onClick={() => void auto.refetch()}>
            {t("teamAgents.retry")}
          </button>
        </div>
      )}
      {visible.length ? (
        <div
          className="research-issue-strip"
          role="region"
          aria-label={t("spaces.entries.researchIssues")}
          ref={strip}
          tabIndex={0}
        >
          <div className="board research-issue-columns">
            {visibleStatuses.map((status) => {
              const rows = visible.filter((card) => card.status === status);
              return (
                <WorkStatusColumn
                  key={status}
                  label={t("researchIssueBoard.status." + status)}
                  count={rows.length}
                  tone={tones[status]}
                >
                  {rows.map(({ offer, claimTitle, run, pending, status: cardStatus }) => (
                    <a
                      key={offer.id}
                      data-research-issue={offer.id}
                      className="board-card research-issue-card"
                      href={href(offer.id)}
                      onClick={(event) => {
                        if (
                          event.button !== 0 ||
                          event.defaultPrevented ||
                          event.metaKey ||
                          event.ctrlKey ||
                          event.shiftKey ||
                          event.altKey
                        )
                          return;
                        memory.current = {
                          workspace,
                          filters,
                          position: {
                            id: offer.id,
                            top: scroll.current?.scrollTop ?? 0,
                            left: strip.current?.scrollLeft ?? 0,
                          },
                        };
                      }}
                    >
                      <span className="meta">{shortId(offer.id)}</span>
                      <strong className="title">{offer.direction.title}</strong>
                      <span className="meta">{claimTitle}</span>
                      {pending && <span className="meta">{t("autoAssignment.waiting")}</span>}
                      {(run?.scopes.executor || run?.scopes.reviewer) && (
                        <dl className="research-issue-roles">
                          {run.scopes.executor && (
                            <>
                              <dt>{t("teamSquads.roles.executor")}</dt>
                              <dd>{run.scopes.executor.agent_name}</dd>
                            </>
                          )}
                          {run.scopes.reviewer && (
                            <>
                              <dt>{t("teamSquads.roles.reviewer")}</dt>
                              <dd>{run.scopes.reviewer.agent_name}</dd>
                            </>
                          )}
                        </dl>
                      )}
                      {run?.progress.blocker ? (
                        <span className="meta">{squadRunError(t, run.progress.blocker, "blocker")}</span>
                      ) : (
                        run &&
                        !run.progress.archived && <span className="meta">{t(`squadRun.stages.${run.stage}`)}</span>
                      )}
                      {offer.input_status !== "ready" && (
                        <span className="meta">{t(`squadRun.inputStatus.${offer.input_status}`)}</span>
                      )}
                      {run?.steps.some((step) => Boolean(step.result_sha256)) && (
                        <span className="meta">{t("researchIssueBoard.deliveryRecorded")}</span>
                      )}
                      {needsHumanDecision(cardStatus) && (
                        <span className="meta">{t(`researchIssueBoard.actionCue.${cardStatus}`)}</span>
                      )}
                    </a>
                  ))}
                </WorkStatusColumn>
              );
            })}
          </div>
        </div>
      ) : (
        <Empty>{t(cards.length ? "researchIssueBoard.noMatches" : "squadRun.noIssues")}</Empty>
      )}
    </>
  );
}
