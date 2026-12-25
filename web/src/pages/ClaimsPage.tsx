import { Fragment, useCallback, useState } from "react";
import { useTranslation } from "react-i18next";
import { Button } from "../ui/Button";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { StatusMark } from "../ui/StatusMark";
import type { ClaimsResponse } from "../api/client";
import { useClaimGraph, useClaims, type InboxItem } from "../api/sections";
import { ClaimProgressSummary, claimProgressText } from "../components/ClaimProgress";
import { ClaimReviewLinks } from "../components/ClaimReviewLinks";
import { LeanStatementBlock } from "../components/LeanStatementBlock";
import { SavedViewsMenu, useSavedViews } from "../components/SavedViewsMenu";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import {
  BoardControls,
  BoardFilterChips,
  useBoardDisplay,
  useCollapsedLanes,
  type BoardDisplay,
} from "../components/BoardControls";
import { ResearchLanes, TrustBadge } from "../components/ResearchLanes";
import { WorkStatusColumn, WorkTable } from "../components/WorkDisplay";
import { WorkSelectionArea, WorkSelectionCheckbox, useWorkItemSelection } from "../components/WorkItemSelection";
import type { BatchAction } from "../shell/batchActions";
import { destinationHref, openInDestinationLabel } from "../shell/spaces";
import { resolveWaiting, useWork } from "../shell/workContext";
import type { ClaimProgress } from "../workbench/claimProgress";
import { errorText } from "../workbench/errorText";
import {
  boardColumns,
  CLAIM_VIEWS,
  inClaimView,
  laneColumns,
  laneGroups,
  matchesSearch,
  sortClaims,
  trustMark,
  type ClaimView,
  type ReviewFilter,
} from "../workbench/claimBoard";
import { claimCode, statusText } from "../workbench/text";
import { domainFilter, domainName } from "../workbench/domains";
import type { AtlasClaim } from "../workbench/types";

function ClaimPreview({
  session,
  claimId,
  id,
  onOpen,
}: {
  session: string;
  claimId: string;
  id: string;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  const graph = useClaimGraph(session, claimId, true);
  const goal = graph.data?.nodes.find((node) => node.kind === "goal");
  return (
    <div className="board-preview" id={id}>
      {graph.isPending ? (
        <LoadingRegion className="board-preview-loading" label={t("notice.loadingClaim")}>
          <PlaceholderBar width="92%" />
          <PlaceholderBar width="74%" />
          <PlaceholderBar variant="code" width="100%" height="64px" />
        </LoadingRegion>
      ) : graph.isError ? (
        <LoadError
          message={errorText(t, graph.error, "graphActions.claimUnavailable")}
          onRetry={() => void graph.refetch()}
          retrying={graph.isFetching}
        />
      ) : goal ? (
        <>
          {goal.statement && <p>{goal.statement}</p>}
          {goal.formula && goal.formula !== goal.statement && goal.formula !== goal.formalization && (
            <p className="math">{goal.formula}</p>
          )}
          {goal.formalization ? (
            <>
              <span className="field-label">{t("detail.lean")}</span>
              <LeanStatementBlock text={goal.formalization} />
            </>
          ) : (
            <p>{t("claimsPage.noLean")}</p>
          )}
        </>
      ) : (
        <p>{t("claimsPage.noStatement")}</p>
      )}
      <Button unstyled className="button" onClick={onOpen}>
        {openInDestinationLabel(t, "map")}
      </Button>
    </div>
  );
}

type SavedClaimViewState = {
  display: BoardDisplay;
  domain: string | null;
  statuses: string[];
  review: ReviewFilter;
  search: string;
};

export function ClaimsPage({
  session,
  sub,
  onOpen,
  claimProgress,
  claimReviews,
  atlasClaims,
  running,
  onNewClaim,
}: {
  session: string;
  sub: string;
  onOpen: (claimId: string) => void;
  claimProgress: ReadonlyMap<string, ClaimProgress>;
  claimReviews: ReadonlyMap<string, readonly InboxItem[]>;
  atlasClaims?: AtlasClaim[];
  running: ReadonlyMap<string, number>;
  /** #326: New claim opens the project's Add theorem entry. */
  onNewClaim?: () => void;
}) {
  const { t } = useTranslation();
  const [expandedClaim, setExpandedClaim] = useState<string | null>(null);
  const [display, setDisplay] = useBoardDisplay();
  const [collapsed, toggleLane] = useCollapsedLanes();
  const [search, setSearch] = useState("");
  const [statuses, setStatuses] = useState<ReadonlySet<string>>(new Set());
  const [review, setReview] = useState<ReviewFilter>("all");
  const layout = display.layout;
  const claims = useClaims(session);
  const counts = new Map((atlasClaims ?? []).map((claim) => [claim.id, claim]));
  const list = claims.data?.claims ?? [];
  const domains = laneGroups(list).map(({ key }) => key);
  // The empty code selects uncategorized claims. A missing filter selects all domains.
  const domain = domainFilter(sub, domains);
  const filter: ClaimView = domain !== null ? "all" : (CLAIM_VIEWS.find((view) => view === sub) ?? "all");
  const blocked = new Map([...counts].map(([id, record]) => [id, record.blocked ?? 0]));
  const codes = new Map(list.map((claim) => [claim.id, claimCode(claim)]));
  const filtered = list.filter((claim) => {
    if (domain !== null && (claim.domain ?? "") !== domain) return false;
    if (statuses.size && !statuses.has(claim.status)) return false;
    const hasReview = (claimReviews.get(claim.id)?.length ?? 0) > 0;
    if (review === "waiting" && !hasReview) return false;
    if (review === "none" && hasReview) return false;
    if (search && !matchesSearch(claim, claimCode(claim), search, domainName(t, claim.domain))) return false;
    return inClaimView(filter, claim.id, { blocked, running, progress: claimProgress });
  });
  const shown = sortClaims(filtered, display.sort, claimProgress);
  const columns = boardColumns(list.map((claim) => claim.status));
  const work = useWork();
  // Highlight the claim belonging to the open waiting item.
  const peekClaim =
    work?.peek?.kind === "claim"
      ? work.peek.id
      : work?.peek?.kind === "waiting"
        ? (resolveWaiting(work.shown, work.peek)?.item.claimId ?? null)
        : null;
  const shownColumns = laneColumns(
    columns,
    shown.map((claim) => claim.status),
  );
  // The reading area follows the filtered domain rows and their status columns.
  const boardOrder = laneGroups(shown).flatMap((lane) =>
    shownColumns.flatMap((status) => lane.claims.filter((claim) => claim.status === status).map(({ id }) => id)),
  );
  const showDomainCol = !display.hiddenColumns.includes("domain");
  const showProgressCol = !display.hiddenColumns.includes("progress");
  const tableColumns = [
    t("workDisplay.claim"),
    ...(showDomainCol ? [t("workDisplay.domain")] : []),
    ...(showProgressCol ? [t("workDisplay.progress")] : []),
  ];
  const tableColumnKeys = ["claim", ...(showDomainCol ? ["domain"] : []), ...(showProgressCol ? ["progress"] : [])];
  const routeFor = useCallback(
    (nextDomain: string | null) =>
      destinationHref("claims", nextDomain !== null ? "domain:" + nextDomain : filter === "all" ? "" : filter),
    [filter],
  );
  const applySavedView = useCallback(
    (state: SavedClaimViewState) => {
      setDisplay(state.display);
      setStatuses(new Set(state.statuses));
      setReview(state.review);
      setSearch(state.search);
      window.location.hash = routeFor(state.domain);
    },
    [routeFor, setDisplay],
  );
  const savedViews = useSavedViews<SavedClaimViewState>("claims", applySavedView);
  const currentViewState: SavedClaimViewState = {
    display,
    domain,
    statuses: [...statuses],
    review,
    search,
  };
  const filters = {
    domain,
    domains,
    statuses,
    allStatuses: columns,
    review,
    search,
  };
  const filterActions = {
    onDomain: (next: string | null) => {
      window.location.hash = routeFor(next);
    },
    onToggleStatus: (status: string) => {
      const next = new Set(statuses);
      if (next.has(status)) next.delete(status);
      else next.add(status);
      setStatuses(next);
    },
    onReview: setReview,
    onSearch: setSearch,
    onClear: () => {
      setSearch("");
      setStatuses(new Set());
      setReview("all");
      if (domain !== null) window.location.hash = routeFor(null);
    },
  };
  const title = domain === null ? t(`claimsPage.filter.${filter}`) : domainName(t, domain);
  const selectionScope = JSON.stringify([session, sub, layout]);
  const selection = useWorkItemSelection(selectionScope, layout === "board" ? [] : shown.map(({ id }) => id));
  const claimOrder = shown.map(({ id }) => id);
  const claimById = new Map(shown.map((claim) => [claim.id, claim]));
  const claimBatchActions: BatchAction[] = work
    ? [
        {
          id: "pin",
          label: t("workSelection.pin"),
          execute: (ids) => {
            const toPin = ids.filter((id) => !work.isRecordPinned("claim", id));
            for (const id of toPin) work.toggleRecordPin("claim", id, claimById.get(id)?.title ?? null);
            return {
              outcomes: ids.map((id) =>
                toPin.includes(id)
                  ? { id, label: claimById.get(id)?.title ?? id, status: "succeeded" as const }
                  : { id, label: claimById.get(id)?.title ?? id, status: "skipped" as const },
              ),
              undo: () => {
                for (const id of toPin) work.toggleRecordPin("claim", id, claimById.get(id)?.title ?? null);
              },
            };
          },
        },
        {
          id: "unpin",
          label: t("workSelection.unpin"),
          execute: (ids) => {
            const toUnpin = ids.filter((id) => work.isRecordPinned("claim", id));
            for (const id of toUnpin) work.toggleRecordPin("claim", id, claimById.get(id)?.title ?? null);
            return {
              outcomes: ids.map((id) =>
                toUnpin.includes(id)
                  ? { id, label: claimById.get(id)?.title ?? id, status: "succeeded" as const }
                  : { id, label: claimById.get(id)?.title ?? id, status: "skipped" as const },
              ),
              undo: () => {
                for (const id of toUnpin) work.toggleRecordPin("claim", id, claimById.get(id)?.title ?? null);
              },
            };
          },
        },
      ]
    : [];

  function openClaimPreview(id: string) {
    if (!work) {
      setExpandedClaim(expandedClaim === id ? null : id);
      return;
    }
    if (work.peek?.kind === "claim" && work.peek.id === id) work.setPeek(null);
    else work.setPeek({ kind: "claim", id, order: layout === "lanes" ? boardOrder : claimOrder });
  }

  function renderClaim(claim: ClaimsResponse["claims"][number]) {
    const record = counts.get(claim.id);
    const progress = claimProgress.get(claim.id);
    const summary = claimProgressText(t, progress, claim.status);
    const live = running.get(claim.id) ?? 0;
    const repeatColumn =
      layout === "board" &&
      (summary.label === statusText(t, claim.status) ||
        (claim.status === "awaiting_interpretation_review" && summary.state === "decision"));
    const reviewItems = claimReviews.get(claim.id);
    const showReview = Boolean(reviewItems?.length);
    const repeatCount = (showReview && summary.state === "review") || (live > 0 && summary.state === "running");
    const showBlocked = Boolean(record?.blocked) && summary.state !== "decision" && summary.state !== "recheck";
    const expanded = work ? peekClaim === claim.id : expandedClaim === claim.id;
    const previewId = "claim-preview-" + claim.id;
    const toggleProps = {
      "aria-expanded": expanded,
      "aria-controls": !work && expanded ? previewId : undefined,
      onClick: () => openClaimPreview(claim.id),
    };
    const name = claim.title || t("sidebar.untitled");
    const claimDomain = domainName(t, claim.domain);
    const obligations = progress?.obligations;
    const bar = obligations && obligations.total > 0 && (
      <span className="progress" aria-hidden="true">
        <span className="done" style={{ width: `${Math.round((obligations.verified / obligations.total) * 100)}%` }} />
      </span>
    );
    const primary = (
      <span className="claim-primary" title={statusText(t, claim.status)}>
        <StatusMark kind="claim" value={claim.status} />
      </span>
    );
    const progressSummary = (
      <ClaimProgressSummary primaryShown {...summary} showState={!repeatColumn && !repeatCount} />
    );
    const trusted = trustMark(claim.status, progress?.assurance) !== null;
    const tags = (trusted || showReview || showBlocked || live > 0) && (
      <div className="tags board-card-tags">
        <TrustBadge status={claim.status} progress={progress} />
        {live > 0 && (
          <span className="tag" data-tone="live">
            <StatusMark kind="job" value="running" />
            {t("claimsPage.running", { count: live })}
          </span>
        )}
        {reviewItems && <ClaimReviewLinks items={reviewItems} />}
        {showBlocked && (
          <span className="tag" data-tone="bad">
            {t("sidebar.blocked", { count: record!.blocked })}
          </span>
        )}
      </div>
    );
    const preview = !work && expanded && (
      <ClaimPreview session={session} claimId={claim.id} id={previewId} onOpen={() => onOpen(claim.id)} />
    );

    const checkbox = <WorkSelectionCheckbox id={claim.id} title={name} selection={selection} />;
    const selected = selection.contains(claim.id);
    if (layout === "table") {
      return (
        <Fragment key={claim.id}>
          <tr data-expanded={expanded} data-work-selected={selected}>
            <td className="work-selection-cell">{checkbox}</td>
            <th scope="row">
              <Button
                unstyled
                className="work-display-name"
                aria-description={statusText(t, claim.status)}
                {...toggleProps}
              >
                {primary}
                {name}
              </Button>
            </th>
            {showDomainCol && <td className="muted">{claimDomain}</td>}
            {showProgressCol && (
              <td>
                <div className="work-display-progress">
                  {progressSummary}
                  {tags}
                </div>
              </td>
            )}
          </tr>
          {preview && (
            <tr className="work-display-detail">
              <td colSpan={tableColumns.length + 1}>{preview}</td>
            </tr>
          )}
        </Fragment>
      );
    }

    const content = (
      <>
        <Button unstyled className="board-card-toggle" aria-description={statusText(t, claim.status)} {...toggleProps}>
          <span className="title">
            {primary}
            {name}
          </span>
          {bar}
          {progressSummary}
          <span className="meta">{claimDomain}</span>
        </Button>
        {tags}
        {preview}
      </>
    );
    return layout === "list" ? (
      <li className="board-card work-selection-row" key={claim.id} data-live={live > 0} data-work-selected={selected}>
        {checkbox}
        <div className="work-selection-row-content">{content}</div>
      </li>
    ) : (
      <article className="board-card" key={claim.id} data-live={live > 0}>
        {content}
      </article>
    );
  }

  return (
    <SectionLayout
      space="work"
      title={t("rail.claims")}
      // #326: views, pins and records live in the Work panel; domains are a filter.
      groups={[]}
    >
      <PageHead
        title={title}
        note={
          !claims.isSuccess
            ? undefined
            : shown.length === list.length
              ? t("researchBoard.countAll", { count: list.length })
              : t("researchBoard.countFiltered", { count: shown.length, total: list.length })
        }
        actions={
          <BoardControls
            filters={filters}
            display={display}
            onDisplay={setDisplay}
            onNew={onNewClaim}
            savedViews={
              <SavedViewsMenu
                views={savedViews.views}
                currentState={currentViewState}
                onSave={savedViews.save}
                onApply={applySavedView}
                onRename={savedViews.rename}
                onTogglePin={savedViews.togglePin}
                onMove={savedViews.move}
                onDelete={savedViews.remove}
              />
            }
            {...filterActions}
          />
        }
      />
      <BoardFilterChips filters={filters} {...filterActions} />
      {claims.isError ? (
        <LoadError
          fill
          message={errorText(t, claims.error, "requestErrors.claims")}
          onRetry={() => void claims.refetch()}
          retrying={claims.isFetching}
        />
      ) : claims.isPending ? (
        <ClaimsLoadingPlaceholder layout={layout} title={title} />
      ) : shown.length === 0 ? (
        <Empty>{t("claimsPage.none")}</Empty>
      ) : layout === "lanes" ? (
        <ResearchLanes
          claims={shown}
          // #326: empty statuses other than In progress and Proved take no width in the domain rows.
          columns={shownColumns}
          display={display}
          collapsed={collapsed}
          onToggleLane={toggleLane}
          atlas={counts}
          progress={claimProgress}
          reviews={claimReviews}
          running={running}
          codes={codes}
          expandedClaim={work ? peekClaim : expandedClaim}
          opensPanel={Boolean(work)}
          onToggleClaim={(id) => {
            if (!work) setExpandedClaim(expandedClaim === id ? null : id);
            else if (work.peek?.kind === "claim" && work.peek.id === id) work.setPeek(null);
            else work.setPeek({ kind: "claim", id, order: boardOrder });
          }}
          renderPreview={(id, previewId) => (
            <ClaimPreview session={session} claimId={id} id={previewId} onOpen={() => onOpen(id)} />
          )}
        />
      ) : layout !== "board" ? (
        <WorkSelectionArea
          key={selectionScope}
          label={title}
          selection={selection}
          linkForId={(id) => `${window.location.origin}/#workbench/claim/${encodeURIComponent(id)}`}
          batchActions={claimBatchActions}
        >
          {layout === "table" ? (
            <WorkTable
              label={title}
              columns={tableColumns}
              columnKeys={tableColumnKeys}
              widthKey="claims"
              selectionLabel={t("workSelection.column")}
            >
              {shown.map(renderClaim)}
            </WorkTable>
          ) : (
            <div className="page-body">
              <ul className="work-display-list" role="list" aria-label={title}>
                {shown.map(renderClaim)}
              </ul>
            </div>
          )}
        </WorkSelectionArea>
      ) : (
        <div className="board">
          {columns.map((status) => {
            const cards = shown.filter((claim) => claim.status === status);
            if (!cards.length && !["open", "proved"].includes(status)) return null;
            return (
              <WorkStatusColumn
                key={status}
                label={statusText(t, status)}
                count={cards.length}
                kind="claim"
                value={status}
              >
                {cards.map(renderClaim)}
              </WorkStatusColumn>
            );
          })}
        </div>
      )}
    </SectionLayout>
  );
}

function ClaimsLoadingPlaceholder({ layout, title }: { layout: "lanes" | "board" | "list" | "table"; title: string }) {
  const { t } = useTranslation();
  const card = (key: string) => (
    <div className="claims-placeholder-card" key={key} aria-hidden="true">
      <PlaceholderBar variant="title" width="76%" />
      <PlaceholderBar width="100%" height="6px" />
      <PlaceholderBar width="48%" />
    </div>
  );
  return (
    <LoadingRegion className="claims-loading-region" label={t("common.loading")}>
      {layout === "table" ? (
        <div aria-hidden="true">
          <WorkTable
            label={title}
            columns={[t("workDisplay.claim"), t("workDisplay.domain"), t("workDisplay.progress")]}
            selectionLabel={t("workSelection.column")}
          >
            {[0, 1, 2, 3].map((row) => (
              <tr key={row}>
                <td className="work-selection-cell">
                  <PlaceholderBar width="16px" height="16px" />
                </td>
                <td>
                  <PlaceholderBar width={row % 2 ? "66%" : "78%"} />
                </td>
                <td>
                  <PlaceholderBar width="64%" />
                </td>
                <td>
                  <PlaceholderBar width="54%" />
                </td>
              </tr>
            ))}
          </WorkTable>
        </div>
      ) : layout === "list" ? (
        <div className="page-body" aria-hidden="true">
          <ul className="work-display-list" role="list">
            {[0, 1, 2, 3].map((row) => (
              <li className="board-card work-selection-row" key={row}>
                <PlaceholderBar width="16px" height="16px" />
                <div className="work-selection-row-content claims-placeholder-lane-cards">
                  <PlaceholderBar variant="title" width={row % 2 ? "62%" : "74%"} />
                  <PlaceholderBar width="42%" />
                </div>
              </li>
            ))}
          </ul>
        </div>
      ) : layout === "board" ? (
        <div className="board" aria-hidden="true">
          {[0, 1].map((column) => (
            <section className="board-column" key={column}>
              <header>
                <PlaceholderBar variant="title" width="112px" />
                <PlaceholderBar width="24px" />
              </header>
              {card(`b-${column}-0`)}
              {card(`b-${column}-1`)}
            </section>
          ))}
        </div>
      ) : (
        <div className="research-lanes" aria-hidden="true">
          <div className="lanes-scroll">
            <div className="lanes-head claims-lanes-placeholder-grid">
              <div className="lanes-corner" />
              <div className="lanes-column">
                <PlaceholderBar variant="title" width="108px" />
              </div>
              <div className="lanes-column">
                <PlaceholderBar variant="title" width="88px" />
              </div>
            </div>
            {[0, 1].map((lane) => (
              <section className="lane" key={lane}>
                <div className="lane-grid claims-lanes-placeholder-grid">
                  <div className="lane-toggle">
                    <span>
                      <PlaceholderBar variant="title" width="96px" />
                      <PlaceholderBar width="64px" />
                    </span>
                  </div>
                  <div className="claims-placeholder-lane-cards">
                    {card(`l-${lane}-0`)}
                    {lane === 0 && card(`l-${lane}-1`)}
                  </div>
                  <div className="claims-placeholder-lane-cards">{card(`l-${lane}-2`)}</div>
                </div>
              </section>
            ))}
          </div>
        </div>
      )}
    </LoadingRegion>
  );
}
