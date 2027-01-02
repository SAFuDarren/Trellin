import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useTranslation } from "react-i18next";
import { Button } from "../ui/Button";
import { LoadError, LoadingRegion, PlaceholderBar } from "../ui/LoadingState";
import { StatusMark } from "../ui/StatusMark";
import { api, type Claim } from "../api/client";
import { useFallbackInterval } from "../api/liveUpdates";
import { useClaimGraph } from "../api/sections";
import { reviewItemHref } from "../shell/reviewItems";
import { canNavigateWork, useWork, type PeekTarget } from "../shell/workContext";
import { trustMark, type Lane } from "../workbench/claimBoard";
import { domainName } from "../workbench/domains";
import { activityNode, buildGraph } from "../workbench/graph";
import {
  activityText,
  blockerText,
  claimCode,
  nodeStatus,
  nodeStatusValue,
  nodeTitle,
  statusText,
  summarize,
  timeText,
} from "../workbench/text";
import type { ActivitySnapshot, GraphNode, GraphSnapshot } from "../workbench/types";
import { LeanStatementBlock } from "./LeanStatementBlock";
import { TrustBadge } from "./ResearchLanes";
import { Splitter } from "./Splitter";
import type { WorkPeekData } from "./WorkPeek";
import "../styles/claim-reader.css";

const WIDTH_KEY = "trellin.work.claim-list-width";
const DEFAULT_WIDTH = 300;
const LIMITS = [240, 440] as const;
function clamp(width: number) {
  return Math.max(LIMITS[0], Math.min(LIMITS[1], Math.round(width)));
}
function readWidth() {
  try {
    const width = Number(window.localStorage.getItem(WIDTH_KEY));
    if (Number.isFinite(width) && width > 0) return clamp(width);
  } catch {
    // Device storage may be unavailable.
  }
  return DEFAULT_WIDTH;
}

export function ClaimReader({
  data,
  target,
  lanes,
  navigation,
}: {
  data: WorkPeekData;
  target: Extract<PeekTarget, { kind: "claim" }>;
  lanes: Lane<Claim>[];
  navigation: ReactNode;
}) {
  const { t } = useTranslation();
  const work = useWork()!;
  const [width, setWidth] = useState(readWidth);
  const list = useRef<HTMLElement>(null);
  const detail = useRef<HTMLElement>(null);
  const claim = data.claims.get(target.id);
  const pinned = work.isPinned(target.id);
  const snapshot = useClaimGraph(data.session, target.id, Boolean(claim));
  const graph = snapshot.data?.claim.id === target.id ? snapshot.data : undefined;

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (!canNavigateWork(event)) return;
      if (event.key.toLowerCase() === "p") {
        event.preventDefault();
        work.togglePin(target.id, claim?.title ?? null);
        return;
      }
      if (event.key === "Enter" && claim) {
        const el = event.target;
        if (el instanceof HTMLElement && el.closest("a, button, summary, details")) return;
        event.preventDefault();
        data.onOpen(claim.id);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [claim, data, target.id, work]);

  useLayoutEffect(() => {
    const selected = list.current?.querySelector<HTMLElement>('[aria-current="true"]');
    const reveal = () => selected?.scrollIntoView({ block: "nearest" });
    reveal();
    if (detail.current) detail.current.scrollTop = 0;
    // Keep repeated J/K and arrow controls usable even when their previous content unmounts.
    if (list.current?.contains(document.activeElement)) selected?.focus({ preventScroll: true });
    else if (!detail.current?.contains(document.activeElement)) detail.current?.focus({ preventScroll: true });
    // At compact widths the list moves above the article and shows fewer rows.
    if (!list.current) return;
    const observer = new ResizeObserver(reveal);
    observer.observe(list.current);
    return () => observer.disconnect();
  }, [target.id]);

  return (
    <main className="claim-reader">
      <div className="claim-reader-panes">
        <nav className="claim-reader-list" aria-label={t("workPeek.claims")} ref={list} style={{ width }}>
          <header>
            <Button unstyled className="button" aria-keyshortcuts="Escape" onClick={() => work.setPeek(null)}>
              {t("claimReader.board")}
            </Button>
            {claim && (
              <span>
                {t("workPeek.position", { index: target.order.indexOf(target.id) + 1, count: target.order.length })}
              </span>
            )}
            {navigation}
          </header>
          <div className="claim-reader-rows">
            {lanes.map(({ key, claims }) => (
              <section key={key}>
                <h3>{domainName(t, key)}</h3>
                {claims.map((entry) => {
                  // The index counts discharged obligations that the graph folds into lemma links.
                  const count = data.progress.get(entry.id)?.obligations;
                  const obligations =
                    data.atlas.get(entry.id)?.nodes.filter((node) => node.kind === "obligation") ?? [];
                  const done = count?.verified ?? obligations.filter((node) => node.status === "verified").length;
                  const total = count?.total ?? obligations.length;
                  return (
                    <Button
                      key={entry.id}
                      unstyled
                      aria-current={entry.id === target.id ? "true" : undefined}
                      data-status={entry.status}
                      onClick={() => work.setPeek({ ...target, id: entry.id })}
                    >
                      <StatusMark kind="claim" value={entry.status} />
                      <span className="sr-only">{statusText(t, entry.status)}</span>
                      <span className="lane-code">{claimCode(entry)}</span>
                      <span className="claim-reader-name">{entry.title || t("sidebar.untitled")}</span>
                      {total > 0 && (
                        <small title={t("researchBoard.segmentsLabel", { done, total })}>
                          {t("researchBoard.progress", { done, total })}
                        </small>
                      )}
                    </Button>
                  );
                })}
              </section>
            ))}
          </div>
        </nav>
        <Splitter
          name="side"
          limits={LIMITS}
          resetValue={DEFAULT_WIDTH}
          value={width}
          label={t("claimReader.resize")}
          onResize={(value) => setWidth(clamp(value))}
          onCommit={(value) => {
            const size = clamp(value);
            setWidth(size);
            try {
              window.localStorage.setItem(WIDTH_KEY, String(size));
            } catch {
              /* Keep the width for this view. */
            }
          }}
        />
        <article
          ref={detail}
          tabIndex={-1}
          className="claim-reader-detail"
          aria-labelledby={claim ? "claim-reader-title" : undefined}
        >
          {!claim ? (
            <div className="page-empty work-pin-missing">
              <p>{t("workPeek.gone")}</p>
              <div className="work-pin-missing-actions">
                {pinned && (
                  <Button unstyled className="button" aria-keyshortcuts="p" onClick={() => work.togglePin(target.id)}>
                    {t("workPeek.unpin")}
                  </Button>
                )}
                <a className="button" href="#claims" onClick={() => work.setPeek(null)}>
                  {t("workPanel.backToWork")}
                </a>
              </div>
            </div>
          ) : (
            <>
              <header>
                <Button
                  unstyled
                  className="button"
                  aria-pressed={pinned}
                  aria-keyshortcuts="p"
                  onClick={() => work.togglePin(claim.id, claim.title)}
                >
                  {t(pinned ? "workPeek.unpin" : "workPeek.pin")}
                </Button>
                <Button
                  unstyled
                  className="button"
                  onClick={() =>
                    data.onAsk({
                      anchor: { claim_id: claim.id, statement_id: graph?.claim.statement_id ?? undefined },
                      title: claim.title || t("sidebar.untitled"),
                      starterScope: "claim",
                    })
                  }
                >
                  {t("projectCanvas.askAgent")}
                </Button>
                <Button unstyled className="button" onClick={() => data.onNewProof(claim.id)}>
                  {t("claimReader.newProof")}
                </Button>
                <Button unstyled className="button" onClick={() => data.onOpen(claim.id)}>
                  {t("claimReader.proof")}
                </Button>
              </header>
              <div className="claim-reader-columns" key={claim.id}>
                <div className="claim-reader-main">
                  <div className="claim-reader-statement">
                    <div className="claim-reader-meta" data-status={claim.status}>
                      <StatusMark kind="claim" value={claim.status} />
                      <span className="lane-code">{claimCode(claim)}</span>
                      <span>{statusText(t, claim.status)}</span>
                      {claim.domain && <span>{domainName(t, claim.domain)}</span>}
                    </div>
                    <h2 id="claim-reader-title" className="claim-reader-title math" aria-live="polite">
                      {claim.title || t("sidebar.untitled")}
                    </h2>
                    {snapshot.isPending ? (
                      <LoadingRegion className="inspector-placeholder-block" label={t("notice.loadingClaim")}>
                        <PlaceholderBar width="94%" />
                        <PlaceholderBar width="78%" />
                        <PlaceholderBar variant="code" width="100%" />
                      </LoadingRegion>
                    ) : graph ? (
                      <ClaimStatement graph={graph} />
                    ) : (
                      <LoadError
                        message={t("claimReader.unavailable")}
                        onRetry={() => void snapshot.refetch()}
                        retrying={snapshot.isFetching}
                      />
                    )}
                  </div>
                  <ClaimNow claim={claim} graph={graph} data={data} />
                  <Obligations claim={claim} graph={graph} data={data} />
                </div>
                <aside className="claim-reader-side">
                  <section aria-label={t("claimReader.trust")}>
                    <h3>{t("claimReader.trust")}</h3>
                    {trustMark(claim.status, data.progress.get(claim.id)?.assurance) ? (
                      <Button unstyled className="claim-reader-evidence" onClick={() => data.onOpen(claim.id)}>
                        <TrustBadge status={claim.status} progress={data.progress.get(claim.id)} />
                      </Button>
                    ) : (
                      <p>{t("claimReader.noProof")}</p>
                    )}
                  </section>
                  <ClaimRelations claim={claim} data={data} />
                  <RecentActivity claim={claim} graph={graph} data={data} />
                </aside>
              </div>
            </>
          )}
        </article>
      </div>
    </main>
  );
}

function ClaimStatement({ graph }: { graph: GraphSnapshot }) {
  const { t } = useTranslation();
  const goal = graph.nodes.find((node) => node.kind === "goal");
  const formula = goal?.formula || goal?.proposition;
  if (!goal || !(goal.statement || formula || goal.formalization)) return <p>{t("claimsPage.noStatement")}</p>;
  return (
    <>
      {goal.statement && goal.statement !== formula && <p>{goal.statement}</p>}
      {formula && <p className="math">{formula}</p>}
      {goal.formalization && (
        <details>
          <summary>{t("detail.lean")}</summary>
          <LeanStatementBlock text={goal.formalization} />
        </details>
      )}
    </>
  );
}

type Reading = { claim: Claim; data: WorkPeekData; graph?: GraphSnapshot };

function ClaimNow({ claim, data, graph }: Reading) {
  const { t } = useTranslation();
  const work = useWork()!;
  const id = claim.id;
  const task = data.proofTask?.claim_id === id ? data.proofTask : undefined;
  const review = work.waiting.find((entry) => entry.claimId === id && entry.kind === "review");
  const decision = work.waiting.find((entry) => entry.claimId === id && entry.row.source === "review");
  const job = data.activity.find((row) => row.claimId === id && row.source === "job" && row.state === "running");
  const queued = data.activity.find((row) => row.claimId === id && row.source === "job" && row.state === "queued");
  const failures = graph?.blockers?.filter((entry) => entry.kind !== "open_obligation") ?? [];
  const blocker = failures.find((entry) => entry.node_id === graph?.focus_id) ?? failures[0] ?? graph?.blockers?.[0];
  const state = data.progress.get(id)?.state;

  function nextStep() {
    const item = review ?? decision;
    if (item)
      return {
        text: t(review ? "claimProgress.states.review" : "claimProgress.states.decision"),
        label: t(review ? "claimReader.review" : "claimReader.reviewDecision"),
        act: () => {
          if (item.row.source === "review" && item.row.item.kind === "review_squad_run") {
            window.location.hash = reviewItemHref(item.row.item);
            return;
          }
          const visible = work.shown.indexOf(item);
          if (visible < 0) work.setWaitingFilter(null);
          work.setPeek({ kind: "waiting", id: item.id, index: visible < 0 ? work.waiting.indexOf(item) : visible });
        },
      };
    if (job || task?.state === "running" || queued)
      return {
        text: t(
          state === "verifying"
            ? "claimProgress.states.verifying"
            : !job && task?.state !== "running"
              ? "claimProgress.states.queued"
              : "claimProgress.states.running",
        ),
        label: t("claimReader.viewRun"),
        act: () => data.onOpen(id, job?.nodeId ?? queued?.nodeId ?? undefined),
      };
    if (claim.status === "proved" || claim.status === "refuted" || task?.state === "verified")
      return {
        text: statusText(t, claim.status),
        label: t("claimReader.inspect"),
        act: () => data.onOpen(id),
      };
    if (
      blocker ||
      data.atlas.get(id)?.blocked ||
      task?.state === "blocked" ||
      task?.blocker ||
      state === "decision" ||
      state === "recheck"
    )
      return {
        text: blocker
          ? blockerText(t, blocker)
          : task?.blocker
            ? t(`errors.${task.blocker}`, { defaultValue: t("claimReader.blocked") })
            : t("claimReader.blocked"),
        label: t("claimReader.blocker"),
        act: () => data.onOpen(id, blocker?.node_id),
      };
    if (task?.can_start && (task.state === "ready" || task.state === "authorized"))
      return {
        text: t("claimProgress.states.ready"),
        label: t("claimReader.start"),
        act: () => data.onNewProof(id),
      };
    return { text: statusText(t, claim.status), label: t("claimReader.inspect"), act: () => data.onOpen(id) };
  }
  const step = nextStep();
  return (
    <section className="claim-reader-now" aria-label={t("claimReader.now")}>
      <div>
        <h3>{t("claimReader.now")}</h3>
        <p>{step.text}</p>
      </div>
      <Button unstyled className="button primary" onClick={step.act}>
        {step.label}
      </Button>
    </section>
  );
}

function Obligations({ claim, data, graph }: Reading) {
  const { t } = useTranslation();
  const count = data.progress.get(claim.id)?.obligations;
  const nodes: GraphNode[] = (graph?.nodes ?? data.atlas.get(claim.id)?.nodes ?? []).filter(
    (node) => node.kind === "obligation",
  );
  return (
    <section className="claim-reader-obligations" aria-label={t("claimReader.obligations")}>
      <h3>{t("claimReader.obligations")}</h3>
      {count && count.total > 0 && <p>{t("claimProgress.obligations", count)}</p>}
      {count?.total === 0 && !nodes.length && <p>{t("claimProgress.noObligations")}</p>}
      {nodes.map((node) => (
        <Button key={node.id} unstyled onClick={() => data.onOpen(claim.id, node.id)}>
          <span>
            {nodeTitle(t, node, { full: true })}
            {node.proposition && <span className="math">{node.proposition}</span>}
          </span>
          <small data-status={node.status}>
            <StatusMark kind="node" value={nodeStatusValue(node, false)} />
            {nodeStatus(t, node) || t("status.open")}
          </small>
        </Button>
      ))}
    </section>
  );
}

function RecentActivity({ claim, data, graph }: Reading) {
  const { t, i18n } = useTranslation();
  const activity = useQuery({
    queryKey: ["activity", claim.id],
    refetchInterval: useFallbackInterval(4000),
    queryFn: async ({ signal }) => {
      const snapshot = await api<ActivitySnapshot>(
        data.session,
        "/api/activity?claim=" + encodeURIComponent(claim.id),
        { signal },
      );
      if (snapshot.claim_id !== claim.id) throw new Error(t("chat.mismatch"));
      return snapshot;
    },
  });
  const recent = [...(activity.data?.activity ?? [])]
    .sort((a, b) => (b.at || b.created_at || "").localeCompare(a.at || a.created_at || ""))
    .slice(0, 5);
  return (
    <section className="claim-reader-activity" aria-label={t("claimReader.activity")}>
      <h3>{t("claimReader.activity")}</h3>
      {activity.isPending ? (
        <p role="status">{t("common.loading")}</p>
      ) : activity.isError ? (
        <p>{t("claimReader.noActivity")}</p>
      ) : (
        !recent.length && <p>{t("chat.emptyClaim")}</p>
      )}
      {recent.map((item) => {
        const { label, state, detail } = activityText(t, item);
        return (
          <Button
            key={item.id}
            unstyled
            onClick={() =>
              data.onOpen(claim.id, graph ? (activityNode(buildGraph(graph), item) ?? undefined) : undefined)
            }
          >
            <span>{label}</span>
            <small>
              {[state, timeText(i18n.language, item.at || item.created_at, true)].filter(Boolean).join(" · ")}
            </small>
            {detail && <span>{summarize(detail, 120)}</span>}
          </Button>
        );
      })}
    </section>
  );
}

/** #342: the claims this claim relies on and the claims that rely on it, each opening here. */
function ClaimRelations({ claim, data }: { claim: Claim; data: WorkPeekData }) {
  const { t } = useTranslation();
  const work = useWork()!;
  const progress = data.progress.get(claim.id);
  const groups = [
    { key: "uses", ids: progress?.uses ?? [] },
    { key: "usedBy", ids: progress?.usedBy ?? [] },
  ].filter(({ ids }) => ids.length > 0);
  if (!groups.length) return null;
  const order = work.peek?.kind === "claim" ? work.peek.order : [];
  return (
    <div className="work-peek-relations">
      {groups.map(({ key, ids }) => (
        <section key={key} aria-label={t(`workPeek.${key}`)}>
          <h3>{t(`workPeek.${key}`)}</h3>
          <ul role="list">
            {ids.map((id) => {
              const related = data.claims.get(id);
              if (!related) return null;
              return (
                <li key={id}>
                  <Button unstyled onClick={() => work.setPeek({ kind: "claim", id, order })}>
                    <span className="lane-code">{claimCode(related)}</span>
                    <span className="work-peek-relation-title">{related.title || t("sidebar.untitled")}</span>
                    <span className="work-peek-relation-status" data-status={related.status}>
                      <StatusMark kind="claim" value={related.status} /> {statusText(t, related.status)}
                    </span>
                  </Button>
                </li>
              );
            })}
          </ul>
        </section>
      ))}
    </div>
  );
}
