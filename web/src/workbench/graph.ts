// Graph model, top-down layout, highlights, assumption impact and live work. Pure functions, unit tested.
import type { TFunction } from "i18next";
import type {
  ActivityRecord,
  ActivitySnapshot,
  Blocker,
  GraphEdge,
  GraphNode,
  GraphSnapshot,
  ProofLedger,
  ImpactEntry,
  ImpactPreview,
} from "./types";
import { claimCode, harnessName, modelName } from "./text";

export const CARD = { width: 216, minWidth: 140, height: 64, horizontalGap: 32, verticalGap: 44, pad: 24 };
const DUMMY_WIDTH = 16;
const CROSSING_SWEEPS = 8;
const TRANSPOSE_PASSES = 4;
export type CardSize = { width: number; height: number };

export function clampCardSize({ width, height }: CardSize): CardSize {
  return {
    width: Math.round(Math.max(CARD.minWidth, Math.min(540, width))),
    height: Math.round(Math.max(60, Math.min(360, height))),
  };
}

export type Edge = GraphEdge & { key: string; drawKind: "actual" | "planned" | "context" };

export type Graph = {
  claim: GraphSnapshot["claim"];
  nodes: Map<string, GraphNode>;
  order: string[];
  edges: Edge[];
  incoming: Map<string, Edge[]>;
  outgoing: Map<string, Edge[]>;
  levels: string[][];
  /** Full bottom-to-top rank ordering including virtual dummy channels for multi-rank edges. */
  layoutLevels?: string[][];
  /** Ordered dummy channel IDs traversed by each multi-rank edge (from source to target). */
  edgeDummies?: Map<string, string[]>;
  blockers: Map<string, Blocker[]>;
  hypotheses: GraphNode[];
  evidenceAliases: Map<string, string>;
  statementId: string | null;
  /** Durable codes from the server, or temporary labels on an older database. */
  codes: Map<string, string>;
  focusId: string | null;
  ledger: ProofLedger | null;
};

function index(edges: Edge[]) {
  const incoming = new Map<string, Edge[]>();
  const outgoing = new Map<string, Edge[]>();
  for (const edge of edges) {
    (incoming.get(edge.target) ?? incoming.set(edge.target, []).get(edge.target)!).push(edge);
    (outgoing.get(edge.source) ?? outgoing.set(edge.source, []).get(edge.source)!).push(edge);
  }
  return { incoming, outgoing };
}

function rankLevels(
  order: string[],
  edges: Edge[],
  outgoing: Map<string, Edge[]>,
): { levels: string[][]; rankOf: Map<string, number> } {
  const indegree = new Map(order.map((id) => [id, 0]));
  const depth = new Map(order.map((id) => [id, 0]));
  for (const edge of edges) indegree.set(edge.target, (indegree.get(edge.target) ?? 0) + 1);
  const queue = order.filter((id) => indegree.get(id) === 0);
  for (const id of queue) {
    for (const edge of outgoing.get(id) ?? []) {
      indegree.set(edge.target, (indegree.get(edge.target) ?? 0) - 1);
      depth.set(edge.target, Math.max(depth.get(edge.target) ?? 0, (depth.get(id) ?? 0) + 1));
      if (indegree.get(edge.target) === 0) queue.push(edge.target);
    }
  }
  const rawLevels: string[][] = [];
  for (const id of order) (rawLevels[depth.get(id) ?? 0] ??= []).push(id);
  const levels = rawLevels.filter(Boolean);
  const rankOf = new Map<string, number>();
  levels.forEach((group, rank) => {
    for (const id of group) rankOf.set(id, rank);
  });
  return { levels, rankOf };
}

function addVirtualLink(map: Map<string, string[]>, from: string, to: string) {
  (map.get(from) ?? map.set(from, []).get(from)!).push(to);
}

function countBetween(lower: string[], upper: string[], upAdj: Map<string, string[]>): number {
  const upperPos = new Map(upper.map((id, pos) => [id, pos]));
  const targets: number[] = [];
  for (const id of lower) {
    const list = upAdj.get(id);
    if (!list || list.length === 0) continue;
    const positions = list
      .map((target) => upperPos.get(target))
      .filter((pos): pos is number => pos !== undefined)
      .sort((a, b) => a - b);
    for (const pos of positions) targets.push(pos);
  }
  let crossings = 0;
  for (let i = 0; i < targets.length; i += 1) {
    const left = targets[i]!;
    for (let j = i + 1; j < targets.length; j += 1) {
      if (left > targets[j]!) crossings += 1;
    }
  }
  return crossings;
}

function totalCrossings(layers: string[][], upAdj: Map<string, string[]>): number {
  let total = 0;
  for (let rank = 0; rank < layers.length - 1; rank += 1) {
    total += countBetween(layers[rank]!, layers[rank + 1]!, upAdj);
  }
  return total;
}

function localCrossings(layers: string[][], rank: number, upAdj: Map<string, string[]>): number {
  let count = 0;
  if (rank > 0) count += countBetween(layers[rank - 1]!, layers[rank]!, upAdj);
  if (rank < layers.length - 1) count += countBetween(layers[rank]!, layers[rank + 1]!, upAdj);
  return count;
}

function transposeLayer(layers: string[][], rank: number, upAdj: Map<string, string[]>, allowEqual: boolean): void {
  const group = layers[rank]!;
  if (group.length < 2) return;
  let improved = true;
  for (let pass = 0; pass < TRANSPOSE_PASSES && improved; pass += 1) {
    improved = false;
    let current = localCrossings(layers, rank, upAdj);
    if (current === 0) break;
    for (let i = 0; i < group.length - 1; i += 1) {
      const a = group[i]!;
      const b = group[i + 1]!;
      group[i] = b;
      group[i + 1] = a;
      const next = localCrossings(layers, rank, upAdj);
      if (next < current || (allowEqual && pass === 0 && next === current)) {
        if (next < current) improved = true;
        current = next;
      } else {
        group[i] = a;
        group[i + 1] = b;
      }
    }
  }
}

function arrangeLayeredGraph(
  baseLevels: string[][],
  rankOf: Map<string, number>,
  edges: Edge[],
  nodes: Map<string, GraphNode>,
  recordedOrder: Map<string, number>,
): { levels: string[][]; layoutLevels: string[][]; edgeDummies: Map<string, string[]> } {
  const layers = baseLevels.map((group) => [...group]);
  const upAdj = new Map<string, string[]>();
  const downAdj = new Map<string, string[]>();
  const edgeDummies = new Map<string, string[]>();
  const dummyOrder = new Map<string, number>();

  // Expand edges spanning > 1 rank into chains of virtual dummy nodes at every intermediate rank.
  edges.forEach((edge, edgeIndex) => {
    const sourceRank = rankOf.get(edge.source);
    const targetRank = rankOf.get(edge.target);
    if (sourceRank === undefined || targetRank === undefined || targetRank <= sourceRank) return;
    if (targetRank === sourceRank + 1) {
      addVirtualLink(upAdj, edge.source, edge.target);
      addVirtualLink(downAdj, edge.target, edge.source);
      return;
    }
    const dummies: string[] = [];
    let prev = edge.source;
    for (let rank = sourceRank + 1; rank < targetRank; rank += 1) {
      const dummyId = `__dummy:${edge.key}:${rank}`;
      dummies.push(dummyId);
      dummyOrder.set(dummyId, recordedOrder.size + edgeIndex * 1000 + rank);
      layers[rank]!.push(dummyId);
      addVirtualLink(upAdj, prev, dummyId);
      addVirtualLink(downAdj, dummyId, prev);
      prev = dummyId;
    }
    addVirtualLink(upAdj, prev, edge.target);
    addVirtualLink(downAdj, edge.target, prev);
    edgeDummies.set(edge.key, dummies);
  });

  // Stable tie-breaker independent of localized titles or transient node statuses.
  const compareStable = (a: string, b: string) => {
    const orderA = recordedOrder.get(a) ?? dummyOrder.get(a) ?? Number.MAX_SAFE_INTEGER;
    const orderB = recordedOrder.get(b) ?? dummyOrder.get(b) ?? Number.MAX_SAFE_INTEGER;
    if (orderA !== orderB) return orderA - orderB;
    const codeA = nodes.get(a)?.code ?? "";
    const codeB = nodes.get(b)?.code ?? "";
    if (codeA !== codeB) return codeA < codeB ? -1 : 1;
    return a < b ? -1 : a > b ? 1 : 0;
  };

  const runSweeps = (startDown: boolean) => {
    const work = layers.map((group) => [...group]);
    let localBest = work.map((group) => [...group]);
    let localBestCrossings = totalCrossings(work, upAdj);

    const sweepLayer = (rank: number, neighbourRank: number, adj: Map<string, string[]>) => {
      const group = work[rank]!;
      if (group.length < 2) return;
      const neighbourGroup = work[neighbourRank]!;
      const neighbourPos = new Map(
        neighbourGroup.map((id, idx) => [id, idx / Math.max(1, neighbourGroup.length - 1)] as const),
      );
      const currentPos = new Map(group.map((id, idx) => [id, idx / Math.max(1, group.length - 1)] as const));
      const barycentre = new Map(
        group.map((id) => {
          const list = (adj.get(id) ?? [])
            .map((neighbour) => neighbourPos.get(neighbour))
            .filter((pos): pos is number => pos !== undefined);
          const mean =
            list.length > 0 ? list.reduce((sum, value) => sum + value, 0) / list.length : (currentPos.get(id) ?? 0);
          return [id, mean] as const;
        }),
      );
      group.sort((a, b) => {
        const diff = (barycentre.get(a) ?? 0) - (barycentre.get(b) ?? 0);
        if (Math.abs(diff) > 1e-9) return diff;
        const prevDiff = (currentPos.get(a) ?? 0) - (currentPos.get(b) ?? 0);
        if (Math.abs(prevDiff) > 1e-9) return prevDiff;
        return compareStable(a, b);
      });
    };

    for (let sweep = 0; sweep < CROSSING_SWEEPS; sweep += 1) {
      const downward = startDown ? sweep % 2 === 0 : sweep % 2 === 1;
      const allowEqual = sweep % 2 === 1;
      if (downward) {
        for (let rank = work.length - 2; rank >= 0; rank -= 1) sweepLayer(rank, rank + 1, upAdj);
      } else {
        for (let rank = 1; rank < work.length; rank += 1) sweepLayer(rank, rank - 1, downAdj);
      }
      // Run adjacent transposition after a full sweep so every adjacent rank is already aligned.
      for (let rank = 0; rank < work.length; rank += 1) transposeLayer(work, rank, upAdj, allowEqual);
      const crossings = totalCrossings(work, upAdj);
      if (crossings < localBestCrossings) {
        localBestCrossings = crossings;
        localBest = work.map((group) => [...group]);
        if (localBestCrossings === 0) break;
      }
    }
    return { bestLayers: localBest, bestCrossings: localBestCrossings };
  };

  const downFirst = runSweeps(true);
  const chosen =
    downFirst.bestCrossings === 0
      ? downFirst
      : (() => {
          const upFirst = runSweeps(false);
          return upFirst.bestCrossings < downFirst.bestCrossings ? upFirst : downFirst;
        })();

  const levels = chosen.bestLayers.map((group) => group.filter((id) => nodes.has(id)));
  return { levels, layoutLevels: chosen.bestLayers, edgeDummies };
}

export function buildGraph(snapshot: GraphSnapshot): Graph {
  // The snapshot is in recorded order, with code and ID breaking ties deterministically.
  // Keep that order independent of localized titles and transient node status.
  const ordered = snapshot.nodes;
  const nodes = new Map(ordered.map((node) => [node.id, node]));
  const recordedOrder = new Map(ordered.map((node, position) => [node.id, position]));
  const evidenceAliases = new Map(
    ordered
      .filter((node) => node.reference?.evidence_id)
      .map((node) => ["evidence:" + node.reference!.evidence_id, node.id] as const),
  );
  const blockers = new Map<string, Blocker[]>();
  for (const blocker of snapshot.blockers ?? [])
    (blockers.get(blocker.node_id) ?? blockers.set(blocker.node_id, []).get(blocker.node_id)!).push(blocker);
  const edges: Edge[] = snapshot.edges
    .filter((edge) => nodes.has(edge.source) && nodes.has(edge.target) && edge.source !== edge.target)
    .map((edge, position) => ({
      ...edge,
      key: `${edge.source}>${edge.target}>${edge.kind}>${position}`,
      drawKind: edge.kind === "scope" ? "context" : edge.kind === "planned" ? "planned" : "actual",
    }));
  const { incoming, outgoing } = index(edges);
  const order = ordered.map((node) => node.id);
  const { levels: rankedLevels, rankOf } = rankLevels(order, edges, outgoing);
  const { levels, layoutLevels, edgeDummies } = arrangeLayeredGraph(rankedLevels, rankOf, edges, nodes, recordedOrder);
  return {
    claim: snapshot.claim,
    nodes,
    order,
    edges,
    incoming,
    outgoing,
    levels,
    layoutLevels,
    edgeDummies,
    blockers,
    hypotheses: ordered.filter((node) => node.kind === "hypothesis" && node.reference?.basis_version_id),
    evidenceAliases,
    statementId: snapshot.claim.statement_id ?? null,
    focusId: snapshot.focus_id ?? null,
    ledger: snapshot.ledger ?? null,
    codes: nodeCodes(snapshot.claim, levels, nodes),
  };
}

function nodeCodes(claim: GraphSnapshot["claim"], levels: string[][], nodes: Map<string, GraphNode>) {
  const codes = new Map<string, string>();
  if (claim.code) {
    for (const node of nodes.values()) {
      if (node.code) codes.set(node.id, node.code);
    }
    return codes;
  }
  const prefix = claimCode(claim);
  [...levels]
    .reverse()
    .flat()
    .forEach((id, position) => {
      codes.set(id, nodes.get(id)?.code || `${prefix}-${String(position + 1).padStart(2, "0")}`);
    });
  return codes;
}

export type Point = { x: number; y: number };
export type Layout = { points: Map<string, Point>; width: number; height: number; paths: Map<string, string> };

function distributePort(x: number, width: number, index: number, count: number): number {
  if (count <= 1) return x + width / 2;
  const margin = Math.min(20, width * 0.15);
  const span = Math.max(0, width - margin * 2);
  return x + margin + (span * (index + 0.5)) / count;
}

/** Dependencies sit below what uses them. Every rank reserves room for its tallest and widest cards and long-edge channels. */
export function layoutGraph(graph: Graph, sizes: ReadonlyMap<string, CardSize>): Layout {
  const sizeOf = (id: string) => sizes.get(id) ?? CARD;
  const isReal = (id: string) => graph.nodes.has(id);
  const slotWidth = (id: string) => (isReal(id) ? sizeOf(id).width : DUMMY_WIDTH);
  const layered = graph.layoutLevels ?? graph.levels;
  const edgeDummies = graph.edgeDummies ?? new Map<string, string[]>();

  const rows = layered
    .slice()
    .reverse()
    .map((slots) => {
      const realSlots = slots.filter(isReal);
      return {
        slots,
        width:
          slots.reduce((total, id) => total + slotWidth(id), 0) + CARD.horizontalGap * Math.max(0, slots.length - 1),
        height: realSlots.reduce((tallest, id) => Math.max(tallest, sizeOf(id).height), 0) || CARD.height,
      };
    });
  const contentWidth = rows.reduce((widest, row) => Math.max(widest, row.width), CARD.width);
  const width = contentWidth + CARD.pad * 2;
  const points = new Map<string, Point>();
  const rowBottomByNode = new Map<string, number>();
  const dummyChannels = new Map<string, { x: number; top: number; bottom: number }>();

  let y = CARD.pad;
  rows.forEach((row, position) => {
    let x = CARD.pad + (contentWidth - row.width) / 2;
    for (const id of row.slots) {
      const slot = slotWidth(id);
      if (isReal(id)) {
        points.set(id, { x, y });
        rowBottomByNode.set(id, y + row.height);
      } else {
        dummyChannels.set(id, { x: x + slot / 2, top: y, bottom: y + row.height });
      }
      x += slot + CARD.horizontalGap;
    }
    y += row.height + (position < rows.length - 1 ? CARD.verticalGap : 0);
  });

  const edgeOrder = new Map(graph.edges.map((edge, idx) => [edge.key, idx]));
  const nodeCenterX = (id: string) => {
    const pt = points.get(id);
    return pt ? pt.x + sizeOf(id).width / 2 : 0;
  };
  const nextWaypointX = (edge: Edge) => {
    const firstDummy = edgeDummies.get(edge.key)?.[0];
    return firstDummy ? (dummyChannels.get(firstDummy)?.x ?? nodeCenterX(edge.target)) : nodeCenterX(edge.target);
  };
  const prevWaypointX = (edge: Edge) => {
    const dummies = edgeDummies.get(edge.key);
    const lastDummy = dummies?.[dummies.length - 1];
    return lastDummy ? (dummyChannels.get(lastDummy)?.x ?? nodeCenterX(edge.source)) : nodeCenterX(edge.source);
  };

  // Spread outgoing and incoming ports along each card's top/bottom edges sorted by neighbour x-position.
  const sourcePortX = new Map<string, number>();
  const targetPortX = new Map<string, number>();
  for (const id of graph.order) {
    const pt = points.get(id);
    if (!pt) continue;
    const cardWidth = sizeOf(id).width;
    const out = [...(graph.outgoing.get(id) ?? [])].sort((a, b) => {
      const diff = nextWaypointX(a) - nextWaypointX(b);
      return Math.abs(diff) > 1e-6 ? diff : (edgeOrder.get(a.key) ?? 0) - (edgeOrder.get(b.key) ?? 0);
    });
    out.forEach((edge, idx) => sourcePortX.set(edge.key, distributePort(pt.x, cardWidth, idx, out.length)));

    const inc = [...(graph.incoming.get(id) ?? [])].sort((a, b) => {
      const diff = prevWaypointX(a) - prevWaypointX(b);
      return Math.abs(diff) > 1e-6 ? diff : (edgeOrder.get(a.key) ?? 0) - (edgeOrder.get(b.key) ?? 0);
    });
    inc.forEach((edge, idx) => targetPortX.set(edge.key, distributePort(pt.x, cardWidth, idx, inc.length)));
  }

  const paths = new Map<string, string>();
  for (const edge of graph.edges) {
    const a = points.get(edge.source);
    const b = points.get(edge.target);
    if (!a || !b) continue;
    let cx = sourcePortX.get(edge.key) ?? a.x + sizeOf(edge.source).width / 2;
    let cy = a.y;
    const bx = targetPortX.get(edge.key) ?? b.x + sizeOf(edge.target).width / 2;
    const targetBottom = b.y + sizeOf(edge.target).height;
    const targetRowBottom = rowBottomByNode.get(edge.target) ?? targetBottom;

    const segments = [`M ${cx} ${cy}`];
    for (const dummyId of edgeDummies.get(edge.key) ?? []) {
      const channel = dummyChannels.get(dummyId);
      if (!channel) continue;
      const midY = (cy + channel.bottom) / 2;
      segments.push(`C ${cx} ${midY}, ${channel.x} ${midY}, ${channel.x} ${channel.bottom}`);
      segments.push(`L ${channel.x} ${channel.top}`);
      cx = channel.x;
      cy = channel.top;
    }

    if (targetRowBottom > targetBottom && cy >= targetRowBottom) {
      const midY = (cy + targetRowBottom) / 2;
      segments.push(`C ${cx} ${midY}, ${bx} ${midY}, ${bx} ${targetRowBottom}`);
      segments.push(`L ${bx} ${targetBottom}`);
    } else {
      const midY = (cy + targetBottom) / 2;
      segments.push(`C ${cx} ${midY}, ${bx} ${midY}, ${bx} ${targetBottom}`);
    }
    paths.set(edge.key, segments.join(" "));
  }
  return { points, width, height: y + CARD.pad, paths };
}

function traceEdges(first: string, edgeIndex: Map<string, Edge[]>, endpoint: "source" | "target"): Set<Edge> {
  const reached = new Set([first]);
  const traversed = new Set<Edge>();
  for (const id of reached) {
    for (const edge of edgeIndex.get(id) ?? []) {
      traversed.add(edge);
      reached.add(edge[endpoint]);
    }
  }
  return traversed;
}

export function impactItems(
  graph: Graph,
  impact: ImpactPreview | undefined,
  assumption: string | null,
): Map<string, ImpactEntry> {
  const results = new Map<string, ImpactEntry>();
  for (const group of [impact?.affected, impact?.scope]) {
    for (const entry of group ?? []) {
      const id = graph.evidenceAliases.get(entry.id) ?? entry.id;
      if (id !== assumption && !results.has(id)) results.set(id, entry);
    }
  }
  return results;
}

/** Which impact label applies: the key under `impact.*`. */
export function impactLineKey(effect: ImpactEntry): string {
  if (effect.relation) return effect.status === "needs_recheck" ? "impact.alreadyRecheck" : "impact.needsRecheck";
  return effect.kind === "obligation" ? "impact.waitingReduction" : "impact.scopeConfirm";
}

export type View = "proof" | "references" | "impact";

export function highlights(
  graph: Graph,
  view: View,
  selected: string | null,
  assumption: string | null,
  affected: Map<string, ImpactEntry>,
): { nodes: Set<string>; edges: Set<Edge> } {
  const nodes = new Set<string>(selected ? [selected] : []);
  const edges = new Set<Edge>();
  if (view === "impact") {
    if (assumption) nodes.add(assumption);
    for (const id of affected.keys()) nodes.add(id);
    for (const edge of graph.edges) if (nodes.has(edge.source) && nodes.has(edge.target)) edges.add(edge);
    return { nodes, edges };
  }
  if (view === "references") {
    for (const edge of graph.edges) if (edge.drawKind !== "planned") edges.add(edge);
  } else if (selected) {
    for (const edge of traceEdges(selected, graph.incoming, "source")) edges.add(edge);
    for (const edge of traceEdges(selected, graph.outgoing, "target")) edges.add(edge);
    for (const edge of graph.outgoing.get(selected) ?? []) {
      if (edge.kind === "planned" && graph.nodes.get(edge.target)?.kind === "reduction") {
        for (const upstream of traceEdges(edge.target, graph.incoming, "source")) edges.add(upstream);
      }
    }
  }
  for (const edge of edges) {
    nodes.add(edge.source);
    nodes.add(edge.target);
  }
  return { nodes, edges };
}

export function activityNode(
  graph: Graph | null,
  record: { node_id?: string; fallback_node_id?: string },
): string | null {
  if (!graph) return null;
  for (const id of [record.node_id, record.fallback_node_id]) {
    if (!id) continue;
    const graphId = graph.evidenceAliases.get(id) ?? id;
    if (graph.nodes.has(graphId)) return graphId;
  }
  return null;
}

export type NodeWork = { running: Map<string, number>; queued: Map<string, number> };

export function liveWork(t: TFunction, graph: Graph | null, activity: ActivitySnapshot | undefined, failed: boolean) {
  const byNode = new Map<string, NodeWork>();
  let running = 0;
  let queued = 0;
  for (const record of failed ? [] : (activity?.activity ?? [])) {
    if (!["running", "queued", "waiting_retry"].includes(record.state)) continue;
    const node = activityNode(graph, record);
    if (!node) continue;
    const entry = byNode.get(node) ?? byNode.set(node, { running: new Map(), queued: new Map() }).get(node)!;
    const bucket = record.state === "running" ? entry.running : entry.queued;
    const name = workName(t, record);
    bucket.set(name, (bucket.get(name) ?? 0) + 1);
    if (record.state === "running") running += 1;
    else queued += 1;
  }
  return { byNode, running, queued };
}

function workName(t: TFunction, record: ActivityRecord): string {
  if (record.kind !== "model") return t(`activityKind.${record.kind}`, { defaultValue: t("activityKind.task") });
  const model = modelName(t, record);
  const agent = harnessName(record.provider ?? record.model_provider);
  return agent && agent !== model ? t("graph.workActor", { agent, model }) : model;
}

export function workLabel(counts: Map<string, number>, separator: string): string {
  return [...counts].map(([name, count]) => (count > 1 ? `${name} ×${count}` : name)).join(separator);
}
