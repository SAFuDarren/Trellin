import { useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useLearningClaims, useLearningGraph } from "../api/sections";
import { workspaceId } from "../api/workspaceEvents";
import { GraphView } from "../components/GraphView";
import { ResearchMethodsView } from "../components/ResearchMethodsView";
import { Empty, PageHead, SectionLayout } from "../components/SectionLayout";
import { evidenceResultHref, learningHref, parseWorkbenchAddress } from "../shell/route";
import { buildGraph, type Edge, type Graph, type NodeWork } from "../workbench/graph";
import { kindText, nodeStatus, nodeTitle, statusText } from "../workbench/text";
import type { GraphEdge, GraphNode } from "../workbench/types";
import "../shell/learning.css";

const NO_WORK = new Map<string, NodeWork>();
const NO_CARD_SIZES = {};
const RELATIONS = ["actual", "scope", "planned", "stale", "manual", "other"] as const;
type Relation = (typeof RELATIONS)[number];

function relationOf(edge: GraphEdge): Relation {
  if (edge.kind === "planned" && edge.relation === "stale_candidate") return "stale";
  if (edge.kind === "actual" || edge.kind === "scope" || edge.kind === "planned" || edge.kind === "manual") {
    return edge.kind;
  }
  return "other";
}

export function LearningPage({
  session,
  workspace,
  workspaceLoading,
  sub,
}: {
  session: string;
  workspace?: string;
  workspaceLoading: boolean;
  sub: string;
}) {
  const { t } = useTranslation();
  const title = t("spaces.entries.learning");
  const isMethods = sub === "methods";
  return (
    <SectionLayout space="work" title={title} groups={[]}>
      <PageHead
        title={isMethods ? t("researchMethods.title") : title}
        actions={
          isMethods ? (
            <a className="button" href="#learning">
              {t("researchMethods.backToWalkthrough")}
            </a>
          ) : (
            <a className="button" href="#learning/methods">
              {t("researchMethods.openMethodsReview")}
            </a>
          )
        }
      />
      {workspaceLoading ? (
        <Empty>{t("common.loading")}</Empty>
      ) : workspaceId(workspace) ? (
        isMethods ? (
          <ResearchMethodsView key={JSON.stringify([session, workspace])} session={session} workspace={workspace} />
        ) : (
          <Walkthrough key={JSON.stringify([session, workspace])} session={session} workspace={workspace} sub={sub} />
        )
      ) : (
        <Unavailable />
      )}
    </SectionLayout>
  );
}

function Unavailable() {
  const { t } = useTranslation();
  return (
    <p className="page-empty" role="alert">
      {t("learning.unavailable")}
    </p>
  );
}

function Walkthrough({ session, workspace, sub }: { session: string; workspace: string; sub: string }) {
  const { t } = useTranslation();
  const address = parseWorkbenchAddress(sub);
  const [focusDetail, setFocusDetail] = useState<string>();
  const returnToOverview = useRef(Boolean(address?.nodeId));
  const overview = useRef<HTMLElement>(null);
  const claimsQuery = useLearningClaims(session, workspace);
  const claims = claimsQuery.isError
    ? []
    : (claimsQuery.data?.claims ?? []).filter((claim) => claim.domain === "lean-core");
  const addressedId = address?.claimId.toLowerCase();
  const claimId = sub ? (workspaceId(addressedId) ? addressedId : null) : (claims[0]?.id ?? null);
  // An address can outlive an inventory snapshot. Resolve it through the workspace's exact graph route.
  const graphQuery = useLearningGraph(session, workspace, claimId);
  const snapshot = graphQuery.isError ? undefined : graphQuery.data;
  const graph = useMemo(() => {
    if (!snapshot) return null;
    const { claim } = snapshot;
    if (
      !claim.statement_id ||
      claim.id !== claimId ||
      claim.domain !== "lean-core" ||
      claim.status === "archived" ||
      claim.status === "superseded"
    )
      return null;
    return buildGraph({
      ...snapshot,
      nodes: snapshot.nodes.filter((node) => node.kind !== "proposed_premise"),
    });
  }, [snapshot, claimId]);
  const claim = claims.find(({ id }) => id === claimId) ?? graph?.claim;
  const choices = graph && !claims.some(({ id }) => id === graph.claim.id) ? [...claims, graph.claim] : claims;

  const selectedId =
    address?.nodeId ?? graph?.order.find((id) => graph.nodes.get(id)?.kind === "goal") ?? graph?.focusId;
  const selected = selectedId ? graph?.nodes.get(selectedId) : undefined;
  useEffect(() => {
    if (!returnToOverview.current || !overview.current) return;
    returnToOverview.current = false;
    overview.current.focus();
  }, [selected]);

  if (!sub && claimsQuery.isPending) return <Empty>{t("common.loading")}</Empty>;
  if (!sub && claimsQuery.isError) return <Unavailable />;
  if (!sub && !claims.length) return <Empty>{t("learning.empty")}</Empty>;
  const goToNode = (nodeId: string) => {
    setFocusDetail(undefined);
    if (claimId && nodeId !== address?.nodeId) window.location.hash = learningHref({ claimId, nodeId });
  };
  const relations = new Set(graph?.edges.map(relationOf));

  return (
    <div className="learning-page">
      <label className="learning-picker">
        <span>{t("learning.proof")}</span>
        {/* trellin-native: Compact walkthrough proof selector in the Learning header with native keyboard type-ahead. */}
        <select
          value={claim?.id ?? ""}
          onChange={(event) => {
            setFocusDetail(undefined);
            window.location.hash = learningHref({ claimId: event.currentTarget.value });
          }}
        >
          {!claim && (
            <option value="" disabled>
              {t("learning.chooseProof")}
            </option>
          )}
          {choices.map(({ id, title }) => (
            <option key={id} value={id}>
              {title || t("sidebar.untitled")}
            </option>
          ))}
        </select>
      </label>
      {claimId && graphQuery.isPending ? (
        <Empty>{t("common.loading")}</Empty>
      ) : graph && selected ? (
        <div className="learning-walkthrough">
          <section className="learning-overview" aria-labelledby="learning-overview-title" ref={overview} tabIndex={-1}>
            <header>
              <h3 id="learning-overview-title">{t("learning.overview")}</h3>
            </header>
            <div className="learning-canvas graph-area">
              <GraphView
                key={graph.claim.id}
                readOnly
                graph={graph}
                view="proof"
                selected={selected.id}
                assumption={null}
                impact={undefined}
                work={NO_WORK}
                running={0}
                queued={0}
                cardSizes={NO_CARD_SIZES}
                onSelect={goToNode}
              />
            </div>
            {relations.size > 0 && (
              <ul className="learning-legend" role="list" aria-label={t("learning.relationships")}>
                {RELATIONS.filter((relation) => relations.has(relation)).map((relation) => (
                  <li key={relation} data-relation={relation}>
                    {t(`learning.relation.${relation}`)}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <NodeDetail graph={graph} node={selected} focus={focusDetail === selected.id} onFollow={setFocusDetail} />
        </div>
      ) : (
        <Unavailable />
      )}
    </div>
  );
}

function NodeDetail({
  graph,
  node,
  focus,
  onFollow,
}: {
  graph: Graph;
  node: GraphNode;
  focus: boolean;
  onFollow: (nodeId: string) => void;
}) {
  const { t } = useTranslation();
  const title = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    if (focus) title.current?.focus();
  }, [focus, node.id]);
  const receipt =
    node.kind === "evidence" && node.verification_status === "verified"
      ? evidenceResultHref(node.reference?.evidence_id)
      : undefined;
  const heading = nodeTitle(t, node, { full: true });
  const status = nodeStatus(t, node);
  const verification = statusText(t, node.verification_status);
  const statement = node.formalization || node.proposition || node.formula;
  const prose = node.statement && node.statement !== heading && node.statement !== statement ? node.statement : null;
  return (
    <section className="learning-detail" id="node-detail" aria-labelledby="learning-node-title">
      <header>
        <div className="learning-node-state">
          <span>{kindText(t, node.kind)}</span>
          {status && <span>{status}</span>}
          {verification && verification !== status && <span>{verification}</span>}
        </div>
        <h3 id="learning-node-title" ref={title} tabIndex={-1}>
          {heading}
        </h3>
      </header>
      {prose && <p>{prose}</p>}
      {statement && (
        <pre>
          <code>{statement}</code>
        </pre>
      )}
      {receipt && (
        <a className="button learning-receipt" href={receipt}>
          {t("workResults.openEvidence")}
        </a>
      )}
      <NodeRelations graph={graph} edges={graph.incoming.get(node.id) ?? []} neighbour="source" onFollow={onFollow} />
      <NodeRelations graph={graph} edges={graph.outgoing.get(node.id) ?? []} neighbour="target" onFollow={onFollow} />
    </section>
  );
}

function NodeRelations({
  graph,
  edges,
  neighbour,
  onFollow,
}: {
  graph: Graph;
  edges: Edge[];
  neighbour: "source" | "target";
  onFollow: (node: string) => void;
}) {
  const { t } = useTranslation();
  if (!edges.length) return null;
  return (
    <div className="learning-relations">
      <h4>{t(neighbour === "source" ? "learning.incoming" : "learning.outgoing")}</h4>
      {RELATIONS.map((relation) => {
        const links = edges.filter((edge) => relationOf(edge) === relation);
        return (
          links.length > 0 && (
            <div className="learning-relations-group" key={relation} data-relation={relation}>
              <h5>{t(`learning.relation.${relation}`)}</h5>
              <ul>
                {links.map((edge) => {
                  const nodeId = edge[neighbour];
                  const node = graph.nodes.get(nodeId)!;
                  const status = nodeStatus(t, node);
                  return (
                    <li key={edge.key}>
                      <a
                        href={learningHref({ claimId: graph.claim.id, nodeId })}
                        onClick={(event) => {
                          if (!event.altKey && !event.ctrlKey && !event.metaKey && !event.shiftKey) onFollow(nodeId);
                        }}
                      >
                        {nodeTitle(t, node, { full: true })}
                      </a>
                      {edge.relation === "refutation" && relation === "actual" && (
                        <span>{t("learning.refutation")}</span>
                      )}
                      {status && <span>{status}</span>}
                    </li>
                  );
                })}
              </ul>
            </div>
          )
        );
      })}
    </div>
  );
}
