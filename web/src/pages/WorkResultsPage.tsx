import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import {
  ScopePremiseReview,
  type LocatePlacement,
  WorkResultFault as Fault,
  resultReasonLabel as reasonLabel,
} from "../components/ScopePremiseReview";
import { ApiError } from "../api/client";
import {
  deliveryKey,
  deliveryPlacementCandidate,
  evidenceKey,
  useCanvasDeliveries,
  useDeliveries,
  useDeliveryPlacementDecision,
  useDeliveryPlacementPreview,
  useDeliveryResult,
  useEvidencePlacementPreview,
  useEvidenceResult,
  useEvidenceResults,
  useWorkOffers,
  type CanvasDelivery,
  type DeliveryPlacementChoice,
  type DeliveryPlacementReceipt,
  type DeliveryPreview as DeliveryPreviewResult,
  type DeliveryResult,
  type EvidenceReceipt,
  type Offer,
  type Page,
  type ResultLiterature,
  type ResultsScope,
} from "../api/workResults";
import { workspaceId as isUuid } from "../api/workspaceEvents";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { TechnicalDetails } from "../components/TechnicalDetails";
import { EVIDENCE_RESULTS_PATH, parseEvidenceResultId, researchIssueHref, workbenchHref } from "../shell/route";
import { clearResultsReturn, openTaskFromResults, peekResultsReturn, type ResultsView } from "../shell/resultsReturn";
import { destinationHref } from "../shell/spaces";
import { StatusMark } from "../ui/StatusMark";
import { timeText } from "../workbench/text";
import "../shell/work-results.css";
import { Button } from "../ui/Button";

const ROOT = "results";

function placementLabel(t: TFunction, status: string) {
  return t(`workResults.placement.${status}`, { defaultValue: t("workResults.unknown") });
}

function deliveryPlacement(item: DeliveryResult) {
  if (item.placement.status !== "unplaced") return item.placement.status;
  if (item.placement.reason !== "claim_binding_unavailable") return "unresolved";
  return item.squad || item.placement_decision ? "unplaced" : "untargeted";
}

function evidencePlacement(receipt: EvidenceReceipt) {
  return receipt.placement.status === "unplaced" ? "unresolved" : receipt.placement.status;
}

function PlacementState({ status, reason }: { status: string; reason?: string }) {
  const { t } = useTranslation();
  return (
    <div className="work-results-placement">
      <span>
        <StatusMark kind="placement" value={status} />
        {placementLabel(t, status)}
      </span>
      {reason && <span className="work-results-muted">{reasonLabel(t, reason)}</span>}
    </div>
  );
}

function Unavailable() {
  const { t } = useTranslation();
  return <Empty>{t("workResults.unavailable")}</Empty>;
}

export function WorkResultsPage({ session, sub, workspace }: ResultsScope & { sub: string }) {
  const { t } = useTranslation();
  const scopeKey = JSON.stringify([session, workspace]);
  const directEvidence = sub.startsWith(`${EVIDENCE_RESULTS_PATH}/`);
  const showingEvidence = directEvidence || sub === EVIDENCE_RESULTS_PATH;
  return (
    <SectionLayout space="work" title={t("spaces.entries.results")} groups={[]}>
      <PageHead title={t("spaces.entries.results")} />
      <nav className="work-results-tabs" aria-label={t("workResults.views")}>
        <a href={destinationHref("agent-work", ROOT)} aria-current={!showingEvidence ? "page" : undefined}>
          {t("workResults.deliveries")}
        </a>
        <a
          href={destinationHref("agent-work", EVIDENCE_RESULTS_PATH)}
          aria-current={showingEvidence ? "page" : undefined}
        >
          {t("workResults.evidence")}
        </a>
      </nav>
      {directEvidence ? (
        <DirectEvidence
          key={JSON.stringify([scopeKey, sub])}
          session={session}
          workspace={workspace}
          evidenceId={parseEvidenceResultId(sub)}
        />
      ) : showingEvidence ? (
        <EvidenceResults key={scopeKey} session={session} workspace={workspace} />
      ) : (
        <DeliveryResults key={scopeKey} session={session} workspace={workspace} />
      )}
    </SectionLayout>
  );
}

function DirectEvidence({ evidenceId, ...scope }: ResultsScope & { evidenceId: string | null }) {
  const { t } = useTranslation();
  const pane = useRef<HTMLElement>(null);
  useEffect(() => {
    pane.current?.focus();
  }, []);
  return (
    <section className="work-results-detail" ref={pane} tabIndex={-1} aria-labelledby="work-results-detail-title">
      <h3 id="work-results-detail-title">{t("workResults.recordDetail")}</h3>
      {evidenceId ? (
        <EvidenceDetail {...scope} selected={evidenceId} />
      ) : (
        <p role="alert">{t("workResults.invalidEvidenceLink")}</p>
      )}
    </section>
  );
}

function DeliveryRow({ item }: { item: DeliveryResult }) {
  const { i18n } = useTranslation();
  return (
    <>
      <div>
        <strong>{item.title}</strong>
        <small>
          {item.agent_name} · {timeText(i18n.language, item.delivered_at, true)}
        </small>
      </div>
      <PlacementState status={deliveryPlacement(item)} />
    </>
  );
}

function DeliveryResults(scope: ResultsScope) {
  const query = useDeliveries(scope);
  const { t } = useTranslation();
  return (
    <Ledger
      query={query}
      identifier={deliveryKey}
      returnScope={{ ...scope, view: "deliveries" }}
      empty={t("workResults.deliveriesEmpty")}
      renderRow={(item) => <DeliveryRow item={item} />}
      renderDetail={(item, openTask) => <DeliveryDetail {...scope} selected={item} onOpenTask={openTask} />}
    />
  );
}

export function CanvasWorkResults({
  claimTitle,
  onLocate,
  ...scope
}: ResultsScope & { claimTitle: (id: string) => string | undefined; onLocate: (id: string) => void }) {
  const { t } = useTranslation();
  const query = useCanvasDeliveries(scope);
  return (
    <Ledger<CanvasDelivery>
      key={JSON.stringify([scope.session, scope.workspace])}
      placement={(item) => item.placement.status}
      returnScope={{ ...scope, view: "canvas" }}
      query={query}
      identifier={deliveryKey}
      empty={t("workResults.deliveriesEmpty")}
      renderRow={(item) => <DeliveryRow item={item} />}
      renderDetail={(item, openTask) => {
        const locatePlacement: LocatePlacement = (id, verify, pending) => {
          const title = claimTitle(id);
          return title ? (
            <Button
              unstyled
              type="button"
              className="button"
              disabled={pending}
              onClick={async (event) => {
                const button = event.currentTarget;
                if ((await verify()) && button.isConnected) onLocate(id);
              }}
            >
              {t("workResults.locateClaim", { title })}
            </Button>
          ) : null;
        };
        const recordedTarget = item.placement_decision?.target_claim_status;
        const locateAttachment =
          recordedTarget && !["archived", "superseded"].includes(recordedTarget) ? locatePlacement : undefined;
        return (
          <>
            {item.source_fidelity === "needs_recheck" && <p>{t("squadRun.inputStatus.needs_recheck")}</p>}
            {item.source_fidelity === "source_unavailable" && <p>{t("squadRun.inputStatus.source_unavailable")}</p>}
            <DeliveryDetail
              {...scope}
              selected={item}
              onOpenTask={openTask}
              locateAttachment={locateAttachment}
              locateRevision={locatePlacement}
            />
          </>
        );
      }}
    />
  );
}

function EvidenceResults(scope: ResultsScope) {
  const query = useEvidenceResults(scope);
  const { t, i18n } = useTranslation();
  return (
    <Ledger
      query={query}
      identifier={evidenceKey}
      empty={t("workResults.evidenceEmpty")}
      renderRow={(receipt) => (
        <>
          <div>
            <strong>{t(`workResults.kinds.${receipt.kind}`, { defaultValue: t("workResults.evidenceRecord") })}</strong>
            <small>
              {t(`workResults.evidenceStatus.${receipt.verdict}`, { defaultValue: t("workResults.unknown") })} ·{" "}
              {timeText(i18n.language, receipt.issued_at, true)}
            </small>
          </div>
          <PlacementState status={evidencePlacement(receipt)} />
        </>
      )}
      renderDetail={(receipt) => <EvidenceDetail {...scope} selected={receipt} />}
    />
  );
}

type LedgerQuery<T> = {
  data?: { pages: Page<T>[] };
  error: unknown;
  isPending: boolean;
  isRefetchError: boolean;
  isFetchNextPageError: boolean;
  hasNextPage: boolean;
  isFetching: boolean;
  isFetchingNextPage: boolean;
  refetch: () => Promise<unknown>;
  fetchNextPage: () => Promise<unknown>;
};

type OpenTaskHandler = (href: string, taskId: string) => void;

function findScrollContainer(element: HTMLElement | null): HTMLElement | null {
  let node = element?.parentElement ?? null;
  while (node) {
    const overflowY = getComputedStyle(node).overflowY;
    if (overflowY === "auto" || overflowY === "scroll") return node;
    node = node.parentElement;
  }
  return (document.scrollingElement as HTMLElement | null) ?? null;
}

function Ledger<T>({
  query,
  identifier,
  placement,
  returnScope,
  empty,
  renderRow,
  renderDetail,
}: {
  query: LedgerQuery<T>;
  identifier: (item: T) => string;
  placement?: (item: T) => string;
  returnScope?: ResultsScope & { view: ResultsView };
  empty: string;
  renderRow: (item: T) => ReactNode;
  renderDetail: (item: T, openTask?: OpenTaskHandler) => ReactNode;
}) {
  const { t } = useTranslation();
  const [selectedKey, setSelectedKey] = useState<string>();
  const [status, setStatus] = useState("");
  const [selectionNotice, setSelectionNotice] = useState<string | null>(null);
  const ledgerRef = useRef<HTMLDivElement>(null);
  const filter = useRef<HTMLSelectElement>(null);
  const detail = useRef<HTMLElement>(null);
  const noticeRef = useRef<HTMLParagraphElement>(null);
  const trigger = useRef<HTMLButtonElement | null>(null);
  const rows = useRef(new Map<string, HTMLButtonElement>());
  const focusTarget = useRef<"detail" | "row">("detail");
  const pendingScroll = useRef<number | null>(null);
  const restoredSelection = useRef(false);
  const first = query.data?.pages[0];
  // A placement can move out of the filtered rows while its exact version is still open.
  const records = new Map(
    query.data?.pages.flatMap((page) => page.items.map((item) => [identifier(item), item] as const)),
  );
  const currentSelection = selectedKey && records.get(selectedKey);
  const hasSelected = Boolean(currentSelection);
  const returnSession = returnScope?.session;
  const returnWorkspace = returnScope?.workspace;
  const returnView = returnScope?.view;
  const hasPlacementFilter = Boolean(placement);

  useEffect(() => {
    if (!returnView || !returnSession) return;
    const saved = peekResultsReturn(returnView);
    if (!saved) return;
    if (saved.workspace !== undefined && returnWorkspace === undefined) return;
    const projectChanged =
      saved.session !== returnSession ||
      (saved.workspace !== undefined && returnWorkspace !== undefined && saved.workspace !== returnWorkspace);
    if (projectChanged) {
      clearResultsReturn(returnView);
      restoredSelection.current = false;
      setStatus("");
      setSelectedKey(undefined);
      setSelectionNotice(t("workResults.selectionProjectChanged"));
      return;
    }
    if (query.isPending) return;
    clearResultsReturn(returnView);
    if (!first || !first.available) return;
    const nextFilter = hasPlacementFilter && saved.filter && first.counts[saved.filter] ? saved.filter : "";
    setStatus(nextFilter);
    if (records.has(saved.selectedKey)) {
      focusTarget.current = "row";
      pendingScroll.current = saved.scrollTop;
      restoredSelection.current = true;
      setSelectionNotice(null);
      setSelectedKey(saved.selectedKey);
    } else {
      restoredSelection.current = false;
      setSelectedKey(undefined);
      setSelectionNotice(t("workResults.selectionUnavailable"));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [returnView, returnSession, returnWorkspace, query.isPending, first, hasPlacementFilter, t]);

  useEffect(() => {
    if (!restoredSelection.current || !selectedKey || query.isPending) return;
    if (!hasSelected) {
      restoredSelection.current = false;
      setSelectedKey(undefined);
      setSelectionNotice(t("workResults.selectionUnavailable"));
    }
  }, [hasSelected, query.isPending, selectedKey, t]);

  useLayoutEffect(() => {
    if (!selectedKey) return;
    if (focusTarget.current === "row") {
      focusTarget.current = "detail";
      const scroller = findScrollContainer(ledgerRef.current);
      if (scroller && pendingScroll.current !== null) scroller.scrollTop = pendingScroll.current;
      pendingScroll.current = null;
      const row = rows.current.get(selectedKey);
      if (row?.isConnected) {
        trigger.current = row;
        row.scrollIntoView?.({ block: "nearest" });
        row.focus({ preventScroll: true });
        return;
      }
    }
    detail.current?.focus();
  }, [selectedKey]);

  useLayoutEffect(() => {
    if (selectionNotice && !query.isPending) noticeRef.current?.focus({ preventScroll: true });
  }, [selectionNotice, query.isPending]);

  const notice = selectionNotice ? (
    <p className="work-results-notice" ref={noticeRef} tabIndex={-1} role="status">
      {selectionNotice}
    </p>
  ) : null;

  if (query.isPending) return <Empty>{t("common.loading")}</Empty>;
  if (!first)
    return (
      <>
        {notice}
        <Fault error={query.error} fallback="load" retry={() => void query.refetch()} />
      </>
    );
  if (!first.available)
    return (
      <>
        {notice}
        <Unavailable />
      </>
    );
  // Counts span every page. Clear a vanished option without treating a refresh as a manual selection.
  if (status && !first.counts[status]) setStatus("");
  if (!records.size)
    return (
      <>
        {notice}
        <Empty>{empty}</Empty>
      </>
    );

  const openTask: OpenTaskHandler | undefined =
    returnScope && selectedKey
      ? (href, taskId) => {
          const scroller = findScrollContainer(ledgerRef.current);
          openTaskFromResults(href, taskId, {
            session: returnScope.session,
            workspace: returnScope.workspace,
            view: returnScope.view,
            selectedKey,
            filter: status,
            scrollTop: scroller?.scrollTop ?? window.scrollY ?? 0,
          });
        }
      : undefined;

  const items = [...records.values()];
  const visibleItems = status && placement ? items.filter((item) => placement(item) === status) : items;
  const total = Object.values(first.counts).reduce((sum, count) => sum + count, 0);
  const ledger = (
    <div className="work-results-ledger" ref={ledgerRef}>
      <div className="work-results-list">
        <p className="work-results-count">{t("workResults.loaded", { total, count: items.length })}</p>
        {visibleItems.length === 0 && <p>{t("workResults.noPageMatches")}</p>}
        <ul>
          {visibleItems.map((item) => {
            const key = identifier(item);
            return (
              <li key={key}>
                <Button
                  unstyled
                  ref={(node) => {
                    if (node) rows.current.set(key, node);
                    else rows.current.delete(key);
                  }}
                  type="button"
                  aria-pressed={key === selectedKey}
                  onClick={(event) => {
                    focusTarget.current = "detail";
                    restoredSelection.current = false;
                    trigger.current = event.currentTarget;
                    setSelectionNotice(null);
                    setSelectedKey(key);
                  }}
                >
                  {renderRow(item)}
                </Button>
              </li>
            );
          })}
        </ul>
        {query.isFetchNextPageError && <Fault error={query.error} fallback="page" />}
        {query.isRefetchError && <Fault error={query.error} fallback="load" retry={() => void query.refetch()} />}
        {query.hasNextPage && (
          <Button
            unstyled
            type="button"
            className="button"
            disabled={query.isFetching}
            onClick={() => void query.fetchNextPage()}
          >
            {t(query.isFetchingNextPage ? "common.loading" : "workResults.more")}
          </Button>
        )}
      </div>
      {currentSelection && (
        <section className="work-results-detail" ref={detail} tabIndex={-1} aria-labelledby="work-results-detail-title">
          <header>
            <h3 id="work-results-detail-title">{t("workResults.recordDetail")}</h3>
            <Button
              unstyled
              type="button"
              className="button"
              onClick={() => {
                const row = selectedKey ? rows.current.get(selectedKey) : undefined;
                const target = trigger.current?.isConnected ? trigger.current : row?.isConnected ? row : filter.current;
                target?.focus();
                restoredSelection.current = false;
                setSelectedKey(undefined);
              }}
            >
              {t("workResults.closeDetail")}
            </Button>
          </header>
          <div key={selectedKey}>{renderDetail(currentSelection, openTask)}</div>
        </section>
      )}
    </div>
  );
  if (!placement || !total)
    return (
      <>
        {notice}
        {ledger}
      </>
    );
  return (
    <>
      {notice}
      <label className="canvas-result-filter">
        {t("workResults.disposition")}
        {/* trellin-native: Inline status filter with direct ref focus restoration and native keyboard selection. */}
        <select
          ref={filter}
          value={status}
          onChange={(event) => {
            restoredSelection.current = false;
            setSelectionNotice(null);
            setStatus(event.target.value);
            setSelectedKey(undefined);
          }}
        >
          <option value="">{t("workResults.allDispositions")}</option>
          {Object.entries(first.counts)
            .filter(([, count]) => count > 0)
            .map(([key, count]) => (
              <option key={key} value={key}>
                {t("workResults.dispositionCount", { label: placementLabel(t, key), count })}
              </option>
            ))}
        </select>
      </label>
      {ledger}
    </>
  );
}

type Field = [string, ReactNode];

const code = (value: string | null | undefined) => (value ? <code>{value}</code> : null);

function Fields({ rows }: { rows: Field[] }) {
  const { t } = useTranslation();
  return (
    <dl className="work-results-fields">
      {rows
        .filter(([, value]) => value != null && value !== "")
        .map(([label, value]) => (
          <div key={label}>
            <dt>{t(`workResults.fields.${label}`)}</dt>
            <dd>{value}</dd>
          </div>
        ))}
    </dl>
  );
}

function AuditFields({ rows, children }: { rows: Field[]; children?: ReactNode }) {
  if (!children && !rows.some(([, value]) => value != null && value !== "")) return null;
  return (
    <TechnicalDetails>
      <Fields rows={rows} />
      {children}
    </TechnicalDetails>
  );
}

const readableActor = (value?: string | null) => (isUuid(value) ? null : value);
const actorId = (value?: string | null) => (isUuid(value) ? code(value) : null);

function DeliveryDetail({
  selected,
  onOpenTask,
  locateAttachment,
  locateRevision,
  ...scope
}: ResultsScope & {
  selected: DeliveryResult;
  onOpenTask?: OpenTaskHandler;
  locateAttachment?: LocatePlacement;
  locateRevision?: LocatePlacement;
}) {
  const query = useDeliveryResult(scope, selected);
  const { t, i18n } = useTranslation();
  const record = query.isError ? selected : (query.data?.item ?? selected);
  const recordedDecision = record.placement_decision ?? selected.placement_decision;
  const issue = record.squad;
  const currentIssue =
    query.isFetchedAfterMount &&
    query.fetchStatus === "idle" &&
    isUuid(scope.workspace) &&
    !record.archived_workspace_id &&
    selected.placement.status !== "historical" &&
    record.placement.status !== "historical" &&
    isUuid(issue?.run_id) &&
    isUuid(issue.offer_id) &&
    selected.squad?.run_id === issue.run_id &&
    selected.squad.offer_id === issue.offer_id;
  // Older databases expose the exact Squad binding only on the paged history row.
  const listedSquad = selected.squad && !record.squad;
  const placement = listedSquad && !record.placement_decision ? selected.placement : record.placement;
  const canPreview = Boolean(
    recordedDecision || (selected.squad && ["execute", "rework"].includes(selected.squad.stage)),
  );
  const status = deliveryPlacement({ ...selected, placement });
  const awaitingHumanReview =
    query.isFetchedAfterMount &&
    query.fetchStatus === "idle" &&
    query.data?.awaitingHumanReview &&
    selected.placement.status !== "historical" &&
    status !== "historical" &&
    !selected.squad;
  const taskStatus = record.status === "delivered" && !awaitingHumanReview ? "deliveryRecorded" : record.status;
  const predecessor = listedSquad && selected.squad?.stage === "rework" ? selected.predecessor : record.predecessor;
  return (
    <>
      <h4>{selected.title}</h4>
      <PlacementState status={status} reason={placement.reason} />
      <Fields
        rows={[
          ["agent", selected.agent_name],
          ["issued", timeText(i18n.language, selected.delivered_at, true)],
        ]}
      />
      {query.isPending ? (
        <p role="status">{t("common.loading")}</p>
      ) : query.isError ? (
        <Fault error={query.error} fallback="detail" retry={() => void query.refetch()} />
      ) : !query.data ? (
        <p>{t("workResults.unavailable")}</p>
      ) : (
        <>
          <Fields
            rows={[
              ["taskStatus", t(`agentWork.status.${taskStatus}`, { defaultValue: t("workResults.unknown") })],
              [
                "reviewDecision",
                record.review
                  ? t(`agentWork.decision.${record.review.decision}`, { defaultValue: t("workResults.unknown") })
                  : null,
              ],
              ["reviewedAt", timeText(i18n.language, record.review?.reviewed_at, true)],
            ]}
          />
          <section className="work-results-subsection" aria-label={t("workResults.machineVerification")}>
            <h5>{t("workResults.machineVerification")}</h5>
            <p>{t("workResults.verificationUnrecorded")}</p>
          </section>
          {query.data.originalAvailable === true ? (
            <div className="work-results-links">
              <a
                href={destinationHref("agent-work", selected.task_id)}
                onClick={(event) => {
                  if (
                    !onOpenTask ||
                    event.defaultPrevented ||
                    event.button !== 0 ||
                    event.metaKey ||
                    event.ctrlKey ||
                    event.shiftKey ||
                    event.altKey
                  )
                    return;
                  event.preventDefault();
                  onOpenTask(destinationHref("agent-work", selected.task_id), selected.task_id);
                }}
              >
                {t("workResults.openTask")}
              </a>
              {currentIssue && <a href={researchIssueHref(issue.offer_id)}>{t("projectCanvas.ideas.viewIssue")}</a>}
            </div>
          ) : (
            <p>
              {t(
                query.data.originalAvailable === false
                  ? "workResults.originalUnavailable"
                  : "workResults.originalUnverified",
              )}
            </p>
          )}
          <ScopePremiseReview
            key={JSON.stringify([scope.session, scope.workspace, selected.squad?.run_id])}
            {...scope}
            selected={selected}
            locateRevision={locateRevision}
          />
          {!canPreview && <p>{t("workResults.noRunContext")}</p>}
        </>
      )}
      {query.data && canPreview && (
        <DeliveryPreview
          {...scope}
          selected={{ ...selected, placement_decision: recordedDecision }}
          detailFailed={query.isError}
          locateAttachment={query.isError ? undefined : locateAttachment}
        />
      )}
      <AuditFields
        rows={[
          ["originWorkspace", code(record.archived_workspace_id ?? selected.archived_workspace_id ?? scope.workspace)],
          ["task", code(selected.task_id)],
          ["generation", selected.generation],
          ["deliveryDigest", code(selected.delivery_sha256)],
          ["squad", code(selected.squad?.run_id ?? recordedDecision?.run_id)],
          ["offer", code(selected.squad?.offer_id)],
          ["review", code(record.review?.id)],
          ["predecessor", code(predecessor?.task_id)],
          ["predecessorGeneration", predecessor?.generation],
          ["predecessorDigest", code(predecessor?.delivery_sha256)],
        ]}
      />
    </>
  );
}

function LiteratureComparison({ literature }: { literature?: ResultLiterature | null }) {
  const { t, i18n } = useTranslation();
  const label = (group: string, value: string) =>
    t(`workResults.literature.${group}.${value}`, { defaultValue: t("workResults.unknown") });
  const title = t("workResults.literature.title");
  const sources = new Map(literature?.claim_sources.map((source) => [source.id, source]));

  return (
    <section className="work-results-subsection" aria-label={title}>
      <h5>{title}</h5>
      {!literature?.available ? (
        <p>{t("workResults.literature.unavailable")}</p>
      ) : literature.reviews.length === 0 ? (
        <p>{t("workResults.literature.empty")}</p>
      ) : (
        <ul className="work-results-pins">
          {literature.reviews.map((review) => (
            <li key={review.id}>
              <Fields
                rows={[
                  ["literatureScope", label("scope", review.scope)],
                  ["assessment", label("assessment", review.assessment)],
                  ["literatureStatus", label("status", review.status)],
                  ["searchScope", review.search_scope],
                  ["comparison", review.comparison],
                  ["reviewedBy", readableActor(review.actor_ref)],
                  ["reviewedAt", timeText(i18n.language, review.recorded_at, true)],
                ]}
              />
              {review.source_ids.map((id) => {
                const source = sources.get(id);
                const status = !source
                  ? "unavailable"
                  : source.retired
                    ? "withdrawn"
                    : source.confirmed_at
                      ? "confirmed"
                      : "pending";
                return (
                  <Fields
                    key={id}
                    rows={[
                      ["literatureSource", source?.title],
                      ["sourceStatus", label("source", status)],
                      ["sourceLocator", source?.locator],
                      ["sourceExcerpt", source?.excerpt],
                      ["sourceRecordedAt", timeText(i18n.language, source?.recorded_at, true)],
                      ["sourceConfirmedBy", readableActor(source?.confirmed_by)],
                      ["sourceConfirmedAt", timeText(i18n.language, source?.confirmed_at, true)],
                    ]}
                  />
                );
              })}
              <AuditFields
                rows={[
                  ["review", code(review.id)],
                  ["reviewedBy", actorId(review.actor_ref)],
                  ["searches", code(review.search_ids.join(", "))],
                ]}
              >
                {review.source_ids.map((id) => {
                  const source = sources.get(id);
                  return (
                    <Fields
                      key={id}
                      rows={[
                        ["literatureSource", source?.title],
                        ["sourceRecord", code(id)],
                        ["sourceIdentifier", code(source?.identifier)],
                        ["sourceDigest", code(source?.source_sha256)],
                        ["sourceArchive", code(source?.archive_sha256)],
                        ["sourceConfirmedBy", actorId(source?.confirmed_by)],
                      ]}
                    />
                  );
                })}
              </AuditFields>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function EvidenceDetail({ selected, ...project }: ResultsScope & { selected: EvidenceReceipt | string }) {
  const query = useEvidenceResult(project, selected);
  const { t, i18n } = useTranslation();
  const direct = typeof selected === "string";
  const unavailable =
    query.isPending || (direct && query.isFetching) ? (
      <p role="status">{t("common.loading")}</p>
    ) : query.isError ? (
      <Fault error={query.error} fallback="detail" retry={() => void query.refetch()} />
    ) : !query.data ? (
      <p>{t("workResults.unavailable")}</p>
    ) : null;
  // A linked record must be read in this session before any cached detail can appear.
  if (direct && unavailable) return unavailable;
  const receipt = query.data?.receipt ?? (direct ? null : selected);
  if (!receipt) return unavailable;
  const scope = query.data?.frozen_scope;
  const check = query.data?.check;
  const evidenceStatus = (key: string) =>
    t(`workResults.evidenceStatus.${key}`, {
      defaultValue: t(`status.${key}`, { defaultValue: t("workResults.unknown") }),
    });
  return (
    <>
      <h4>{scope?.title || t("workResults.evidenceRecord")}</h4>
      <PlacementState status={evidencePlacement(receipt)} reason={receipt.placement.reason} />
      <section className="work-results-subsection" aria-label={t("workResults.machineVerification")}>
        <h5>{t("workResults.machineVerification")}</h5>
        {receipt.needs_recheck && <p role="status">{t("workResults.reasons.evidence_needs_recheck")}</p>}
        <Fields
          rows={[
            ["verdict", evidenceStatus(receipt.verdict)],
            ["scopeMatch", evidenceStatus(receipt.diff_status)],
            ["checkedType", code(check?.actual_type)],
            ["statementType", check?.statement_type !== check?.actual_type ? code(check?.statement_type) : null],
            ["checkRecordedAt", timeText(i18n.language, check?.recorded_at, true)],
            ["issued", timeText(i18n.language, receipt.issued_at, true)],
          ]}
        />
      </section>
      {unavailable || !query.data ? (
        unavailable
      ) : (
        <>
          {scope ? (
            <section className="work-results-subsection">
              <h5>{t("workResults.frozenScope")}</h5>
              {scope.statement && <p className="work-results-statement">{scope.statement}</p>}
              {scope.hypotheses && scope.hypotheses.length > 0 && (
                <dl className="work-results-fields">
                  {scope.hypotheses.map((item) => (
                    <div key={item.label}>
                      <dt>{item.label}</dt>
                      <dd>{item.statement}</dd>
                    </div>
                  ))}
                </dl>
              )}
              {scope.conclusion && scope.conclusion.statement !== scope.statement && (
                <Fields rows={[["conclusion", scope.conclusion.statement]]} />
              )}
              <div className="work-results-links">
                <a href={workbenchHref({ claimId: receipt.claim_id })}>{t("workResults.openClaim")}</a>
                {receipt.placement.node_id && receipt.placement.node_id !== `goal:${receipt.claim_id}` && (
                  <a href={workbenchHref({ claimId: receipt.claim_id, nodeId: receipt.placement.node_id })}>
                    {t("workResults.openTarget")}
                  </a>
                )}
              </div>
            </section>
          ) : (
            <p>{t("workResults.reasons.frozen_claim_unavailable")}</p>
          )}
          <section className="work-results-subsection">
            <h5>{t("workResults.provenance")}</h5>
            <Fields
              rows={[
                ["verifier", receipt.verifier_name],
                ["humanReview", evidenceStatus(receipt.review_status)],
                ["reviewedBy", readableActor(receipt.reviewed_by)],
                ["reviewedAt", timeText(i18n.language, receipt.reviewed_at, true)],
              ]}
            />
          </section>
          <section className="work-results-subsection" aria-label={t("workResults.sourceFidelity.title")}>
            <h5>{t("workResults.sourceFidelity.title")}</h5>
            <p>
              {t(
                query.data.source_fidelity?.status === "not_recorded"
                  ? "workResults.sourceFidelity.notRecorded"
                  : "workResults.sourceFidelity.unavailable",
              )}
            </p>
          </section>
          <LiteratureComparison literature={query.data.literature} />
          {scope && receipt.placement.status === "attached" ? (
            <EvidencePreview {...project} selected={receipt} />
          ) : (
            <p>{t("workResults.noEvidenceContext")}</p>
          )}
        </>
      )}
      <AuditFields
        rows={[
          ["evidence", code(receipt.evidence_id)],
          ["issuanceDigest", code(receipt.issuance_sha256)],
          ["artifactDigest", code(receipt.artifact_sha256)],
          ["claim", code(receipt.claim_id)],
          ["claimDigest", code(receipt.contract_sha256)],
          ["attempt", code(receipt.attempt_id)],
          ["auditAttempt", code(receipt.audit_attempt_id)],
          ["verificationAttempt", code(receipt.verification_attempt_id)],
          ["verifierVersion", receipt.verifier_version],
          ["review", code(receipt.review_id)],
          ["reviewedBy", actorId(receipt.reviewed_by)],
          ["check", code(check?.id ?? receipt.lean_check_id)],
          ["checkDigest", code(check?.sha256)],
          ["checkTarget", check?.target],
          ["statement", code(check?.statement_id)],
          ["statementVersion", check?.statement_version],
          ["statementDigest", code(check?.statement_sha256)],
        ]}
      />
    </>
  );
}

function PreviewFrame({ children, note = "workResults.previewNote" }: { children: ReactNode; note?: string }) {
  const { t } = useTranslation();
  return (
    <section className="work-results-subsection work-results-preview">
      <h5>{t("workResults.preview")}</h5>
      <p className="work-results-muted">{t(note)}</p>
      {children}
    </section>
  );
}

function PreviewRead({
  query,
  disabled,
  children,
}: {
  query: { isFetching: boolean; isError: boolean; error: unknown; refetch: () => Promise<unknown> };
  disabled?: boolean;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <>
      <Button
        unstyled
        type="button"
        className="button"
        disabled={disabled || query.isFetching}
        onClick={() => void query.refetch()}
      >
        {t(query.isFetching ? "common.loading" : "workResults.previewAction")}
      </Button>
      <div aria-live="polite" className="work-results-preview-output">
        {!query.isFetching && (query.isError ? <Fault error={query.error} fallback="preview" /> : children)}
      </div>
    </>
  );
}

function PinnedInputs({ inputs }: { inputs: DeliveryPreviewResult["candidate_inputs"] }) {
  const { t } = useTranslation();
  if (!inputs?.length) return null;
  return (
    <ul className="work-results-pins" aria-label={t("workResults.pins")}>
      {inputs.map((pin) => (
        <li key={pin.reference_id}>
          <Fields
            rows={[
              ["inputSource", code(pin.source_id)],
              ["inputReference", code(pin.reference_id)],
              ["inputDigest", code(pin.sha256)],
            ]}
          />
        </li>
      ))}
    </ul>
  );
}

function DeliveryPlacementContext({
  proposal,
  review,
  run,
  inputs,
  receipt,
}: {
  proposal: DeliveryPreviewResult["proposal"];
  review: DeliveryPreviewResult["accepting_review"];
  run?: DeliveryPreviewResult["run"];
  inputs?: DeliveryPreviewResult["candidate_inputs"];
  receipt?: DeliveryPlacementReceipt;
}) {
  const { t } = useTranslation();
  return (
    <>
      {inputs && (
        <p className="work-results-muted">
          {inputs.length
            ? t("workResults.pinnedInputCount", { count: inputs.length })
            : t("workResults.placementDecision.noInputs")}
        </p>
      )}
      {proposal && (
        <a href={workbenchHref({ claimId: proposal.target.claim_id, nodeId: proposal.target.node_id })}>
          {t("workResults.openTarget")}
        </a>
      )}
      <AuditFields
        rows={[
          ["placementAction", code(receipt?.action_id)],
          ["placementDigest", code(receipt?.proposal_sha256)],
          ["acceptingReview", code(review?.task_id)],
          ["reviewDigest", code(review?.delivery_sha256)],
          ["reviewGeneration", review?.generation],
          ["offer", code(proposal?.basis.offer_id ?? run?.offer_id)],
          ["squad", code(proposal?.basis.run_id ?? run?.id)],
          ["noteRevision", code(proposal?.basis.proof_note?.draft_revision)],
          ["noteNode", code(proposal?.basis.proof_note?.node_id)],
          ["targetClaim", code(proposal?.target.claim_id)],
          ["targetNode", code(proposal?.target.node_id)],
          ["claimDigest", code(proposal?.target.contract_sha256)],
        ]}
      >
        {inputs?.length ? <PinnedInputs inputs={inputs} /> : null}
      </AuditFields>
    </>
  );
}

function DeliveryPreview({
  selected,
  locateAttachment,
  detailFailed,
  ...scope
}: ResultsScope & {
  selected: DeliveryResult;
  locateAttachment?: LocatePlacement;
  detailFailed: boolean;
}) {
  const query = useDeliveryPlacementPreview(scope, selected);
  const decision = useDeliveryPlacementDecision(scope, selected);
  const { t, i18n } = useTranslation();
  const result = query.data;
  const receipt = decision.data ?? result?.decision;
  const receiptRegion = useRef<HTMLElement>(null);
  useEffect(() => {
    // Only a local write can leave focus on the body when its submit button disappears.
    if (decision.data && document.activeElement === document.body) receiptRegion.current?.focus();
  }, [decision.data]);
  const candidate = deliveryPlacementCandidate(result);
  const submitted = decision.variables;
  const error = decision.error;
  const rejected = error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 408;
  const retry = decision.isError && !rejected && submitted ? () => decision.mutate(submitted) : undefined;

  function submit(choice: DeliveryPlacementChoice) {
    if (!candidate || !decision.isIdle || query.isFetching || query.isError) return;
    const { basis, proposal_sha256 } = candidate;
    decision.mutate({
      basis,
      request: {
        run_id: basis.proposal.basis.run_id,
        action_id: crypto.randomUUID(),
        decision: choice,
        proposal_sha256,
      },
    });
  }

  function refresh() {
    decision.reset();
    return query.refetch();
  }

  async function verifyAttachment() {
    const fresh = await query.refetch();
    return Boolean(
      fresh.isSuccess &&
        fresh.data?.placement.status === "attached" &&
        fresh.data.decision?.action_id === receipt?.action_id,
    );
  }

  // Keep the verified receipt visible through a failed refresh, with no decision controls.
  if (detailFailed && !decision.data) return null;
  if (receipt) {
    const status = receipt.decision === "attach" ? "attached" : "dismissed";
    return (
      <section
        ref={receiptRegion}
        tabIndex={-1}
        className="work-results-subsection"
        aria-label={t("workResults.placementDecision.receipt")}
      >
        <h5>{t("workResults.placementDecision.receipt")}</h5>
        {result?.decision && result.placement.status !== status && (
          <div role="status">
            <PlacementState status={result.placement.status} reason={result.placement.reason} />
          </div>
        )}
        <Fields
          rows={[
            ["placementDecision", placementLabel(t, status)],
            ["placementRecorded", timeText(i18n.language, receipt.recorded_at, true)],
          ]}
        />
        {result?.available &&
          result.placement.status === "attached" &&
          !query.isError &&
          receipt.decision === "attach" &&
          locateAttachment?.(receipt.claim_id, verifyAttachment, query.isFetching)}
        <DeliveryPlacementContext
          proposal={receipt.basis.proposal}
          review={receipt.basis.accepting_review}
          inputs={receipt.basis.inputs}
          receipt={receipt}
        />
      </section>
    );
  }

  return (
    <PreviewFrame note="workResults.placementDecision.previewNote">
      <PreviewRead query={{ ...query, refetch: refresh }} disabled={decision.isPending || Boolean(retry)}>
        {result && !rejected && (
          <>
            <PlacementState status={result.placement.status} reason={result.placement.reason} />
            <DeliveryPlacementContext
              proposal={result.proposal}
              review={result.accepting_review}
              run={result.run}
              inputs={candidate?.basis.inputs}
            />
            {candidate && decision.isIdle && (
              <div className="work-results-placement-actions">
                <p className="work-results-muted">{t("workResults.placementDecision.explain")}</p>
                <Button unstyled type="button" className="button primary-button" onClick={() => submit("attach")}>
                  {t("workResults.placementDecision.attach")}
                </Button>
                <Button unstyled type="button" className="button" onClick={() => submit("dismiss")}>
                  {t("workResults.placementDecision.dismiss")}
                </Button>
              </div>
            )}
            {result.proposal && !candidate && (
              <p className="work-results-muted">{t("workResults.placementDecision.unavailable")}</p>
            )}
          </>
        )}
        {decision.isPending && <p role="status">{t("workResults.placementDecision.recording")}</p>}
        {decision.isError && (
          <Fault error={error} fallback={rejected ? "decisionRejected" : "decisionUnknown"} retry={retry} />
        )}
      </PreviewRead>
    </PreviewFrame>
  );
}

function EvidencePreview({ selected, ...scope }: ResultsScope & { selected: EvidenceReceipt }) {
  const { t } = useTranslation();
  const offers = useWorkOffers(scope);
  const [offerId, setOfferId] = useState("");
  const options = offers.data?.items.filter((offer) => offer.direction.claim_id === selected.claim_id) ?? [];
  const offer = options.find((item) => item.id === offerId);
  return (
    <PreviewFrame>
      {!scope.workspace ? (
        <p>{t("workResults.noWorkspace")}</p>
      ) : offers.isPending ? (
        <p role="status">{t("common.loading")}</p>
      ) : offers.isError ? (
        <Fault error={offers.error} fallback="offers" retry={() => void offers.refetch()} />
      ) : options.length === 0 ? (
        <p>{t("workResults.noOffers")}</p>
      ) : (
        <>
          <label className="work-results-picker">
            <span>{t("workResults.pickOffer")}</span>
            {/* trellin-native: Compact offer picker inside the result panel with native keyboard type-ahead. */}
            <select value={offer?.id ?? ""} onChange={(event) => setOfferId(event.target.value)}>
              <option value="">{t("workResults.chooseOffer")}</option>
              {options.map((item) => {
                const title = item.direction.title;
                const matchingTitles = options.filter((option) => option.direction.title === title);
                return (
                  <option key={item.id} value={item.id}>
                    {matchingTitles.length === 1
                      ? title
                      : t("workResults.offerOption", { title, position: matchingTitles.indexOf(item) + 1 })}
                  </option>
                );
              })}
            </select>
          </label>
          {options.length > 1 && <p className="work-results-muted">{t("workResults.severalOffers")}</p>}
          <EvidencePreviewRead key={offer?.id ?? ""} {...scope} selected={selected} offer={offer} />
        </>
      )}
    </PreviewFrame>
  );
}

function EvidencePreviewRead({
  selected,
  offer,
  ...scope
}: ResultsScope & { selected: EvidenceReceipt; offer?: Offer }) {
  const query = useEvidencePlacementPreview(scope, selected, offer);
  const { t } = useTranslation();
  const result = query.data;
  const proposal = result?.proposal;
  return (
    <PreviewRead query={query} disabled={!offer}>
      {result && (
        <>
          <PlacementState status={result.placement.status} reason={result.placement.reason} />
          {result.offer.inputs.length > 0 && (
            <p className="work-results-muted">
              {t("workResults.pinnedInputCount", { count: result.offer.inputs.length })}
            </p>
          )}
          {proposal && (
            <a href={workbenchHref({ claimId: proposal.claim_id, nodeId: proposal.node_id })}>
              {t("workResults.openTarget")}
            </a>
          )}
          <AuditFields
            rows={[
              ["offer", code(result.offer.id)],
              ["evidence", code(result.evidence_id)],
              ["offerClaim", code(result.offer.claim_id)],
              ["noteRevision", code(result.offer.proof_note?.draft_revision)],
              ["noteNode", code(result.offer.proof_note?.node_id)],
              ["targetClaim", code(proposal?.claim_id)],
              ["targetNode", code(proposal?.node_id)],
              ["claimDigest", code(proposal?.contract_sha256)],
            ]}
          >
            {result.offer.inputs.length ? <PinnedInputs inputs={result.offer.inputs} /> : null}
          </AuditFields>
        </>
      )}
    </PreviewRead>
  );
}
