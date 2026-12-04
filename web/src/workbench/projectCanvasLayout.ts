import type { ProjectClaim } from "../api/projectCanvas";
import type { Point } from "./graph";

export const CANVAS_CARD_WIDTH = 192;
export const CANVAS_CARD_HEIGHT = 80;
export const CANVAS_COLUMN_STEP = 240;
export const CANVAS_ROW_STEP = 128;

function overlaps(a: Point, b: Point): boolean {
  return Math.abs(a.x - b.x) < CANVAS_CARD_WIDTH && Math.abs(a.y - b.y) < CANVAS_CARD_HEIGHT;
}

function rankByDerivation(
  orderedIds: readonly string[],
  incoming: ReadonlyMap<string, string[]>,
  outgoing: ReadonlyMap<string, string[]>,
): string[][] {
  const indegree = new Map(orderedIds.map((id) => [id, incoming.get(id)?.length ?? 0]));
  const depth = new Map(orderedIds.map((id) => [id, 0]));
  const queue = orderedIds.filter((id) => indegree.get(id) === 0);
  const visited = new Set<string>();

  for (let index = 0; index < queue.length; index += 1) {
    const id = queue[index]!;
    visited.add(id);
    const nextDepth = (depth.get(id) ?? 0) + 1;
    for (const target of outgoing.get(id) ?? []) {
      depth.set(target, Math.max(depth.get(target) ?? 0, nextDepth));
      const remaining = (indegree.get(target) ?? 1) - 1;
      indegree.set(target, remaining);
      if (remaining === 0) queue.push(target);
    }
  }

  if (visited.size < orderedIds.length) {
    for (const id of orderedIds) {
      if (visited.has(id)) continue;
      const resolvedParents = (incoming.get(id) ?? []).filter((parent) => visited.has(parent));
      const fallback = resolvedParents.length
        ? Math.max(...resolvedParents.map((parent) => depth.get(parent) ?? 0)) + 1
        : 0;
      depth.set(id, Math.max(depth.get(id) ?? 0, fallback));
    }
  }

  const levels: string[][] = [];
  for (const id of orderedIds) {
    (levels[depth.get(id) ?? 0] ??= []).push(id);
  }
  return levels.filter((layer) => layer.length > 0);
}

function arrangeLayers(
  levels: string[][],
  incoming: ReadonlyMap<string, string[]>,
  outgoing: ReadonlyMap<string, string[]>,
): void {
  const isConnected = (id: string) => (incoming.get(id)?.length ?? 0) > 0 || (outgoing.get(id)?.length ?? 0) > 0;
  if (levels[0]) {
    levels[0].sort((a, b) => Number(isConnected(b)) - Number(isConnected(a)) || a.localeCompare(b));
  }

  const columnRatio = new Map<string, number>();
  const recordPositions = (layer: readonly string[]) => {
    const span = Math.max(1, layer.length - 1);
    layer.forEach((id, index) => columnRatio.set(id, index / span));
  };
  for (const layer of levels) recordPositions(layer);

  const sortLayer = (layer: string[], neighbors: ReadonlyMap<string, string[]>, keepRootGroup: boolean) => {
    const averages = new Map(
      layer.map((id) => {
        const adjacent = (neighbors.get(id) ?? []).filter((other) => columnRatio.has(other));
        const score = adjacent.length
          ? adjacent.reduce((sum, other) => sum + (columnRatio.get(other) ?? 0), 0) / adjacent.length
          : (columnRatio.get(id) ?? 0);
        return [id, score] as const;
      }),
    );
    layer.sort((a, b) => {
      if (keepRootGroup) {
        const groupDelta = Number(isConnected(b)) - Number(isConnected(a));
        if (groupDelta !== 0) return groupDelta;
      }
      return (averages.get(a) ?? 0) - (averages.get(b) ?? 0) || a.localeCompare(b);
    });
    recordPositions(layer);
  };

  for (let row = 1; row < levels.length; row += 1) {
    sortLayer(levels[row]!, incoming, false);
  }
  for (let row = levels.length - 2; row >= 0; row -= 1) {
    sortLayer(levels[row]!, outgoing, row === 0);
  }
}

/**
 * Place project claims in top-to-bottom derivation layers from recorded `uses` dependencies
 * while preserving manually saved card positions and falling back to a compact grid when flat.
 */
export function layoutProjectCanvasClaims(
  claims: readonly Pick<ProjectClaim, "id" | "uses">[],
  savedPositions: Readonly<Record<string, Point>>,
): Map<string, Point> {
  const ordered = [...claims].sort((a, b) => a.id.localeCompare(b.id));
  const orderedIds = ordered.map((claim) => claim.id);
  const visible = new Set(orderedIds);
  const incoming = new Map<string, string[]>(orderedIds.map((id) => [id, []]));
  const outgoing = new Map<string, string[]>(orderedIds.map((id) => [id, []]));
  let edgeCount = 0;

  for (const claim of ordered) {
    for (const prerequisite of new Set(claim.uses ?? [])) {
      if (prerequisite !== claim.id && visible.has(prerequisite)) {
        incoming.get(claim.id)!.push(prerequisite);
        outgoing.get(prerequisite)!.push(claim.id);
        edgeCount += 1;
      }
    }
  }

  if (edgeCount === 0) {
    const columns = Math.min(3, Math.max(1, Math.ceil(Math.sqrt(ordered.length))));
    return new Map(
      ordered.map((claim, index) => [
        claim.id,
        savedPositions[claim.id] ?? {
          x: (index % columns) * CANVAS_COLUMN_STEP,
          y: Math.floor(index / columns) * CANVAS_ROW_STEP,
        },
      ]),
    );
  }

  const levels = rankByDerivation(orderedIds, incoming, outgoing);
  arrangeLayers(levels, incoming, outgoing);

  const positions = new Map<string, Point>();
  for (const id of orderedIds) {
    const saved = savedPositions[id];
    if (saved) positions.set(id, saved);
  }

  const maxColumns = Math.max(1, ...levels.map((layer) => layer.length));
  levels.forEach((layer, row) => {
    const rowOffset = ((maxColumns - layer.length) * CANVAS_COLUMN_STEP) / 2;
    layer.forEach((id, column) => {
      if (positions.has(id)) return;
      let candidate: Point = {
        x: Math.round(rowOffset + column * CANVAS_COLUMN_STEP),
        y: row * CANVAS_ROW_STEP,
      };
      const occupied = [...positions.values()];
      while (occupied.some((point) => overlaps(point, candidate))) {
        candidate = { x: candidate.x + CANVAS_COLUMN_STEP, y: candidate.y };
      }
      positions.set(id, candidate);
    });
  });

  return positions;
}
