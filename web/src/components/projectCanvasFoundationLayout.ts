import type { ProjectCanvasFoundations, ProjectFoundation } from "../api/projectCanvas";
import type { Point } from "../workbench/graph";
import { CANVAS_COLUMN_STEP, CANVAS_ROW_STEP } from "../workbench/projectCanvasLayout";

export type FoundationPlacement = { node: ProjectFoundation; targets: string[]; point: Point };

export function placeProjectCanvasFoundations(
  foundations: ProjectCanvasFoundations | undefined,
  claims: ReadonlyMap<string, { point: Point }>,
): FoundationPlacement[] {
  if (!foundations || !claims.size) return [];
  const targetsBySource = new Map<string, Set<string>>();
  for (const { source, target } of foundations.edges) {
    if (!claims.has(target)) continue;
    const targets = targetsBySource.get(source) ?? new Set<string>();
    targets.add(target);
    targetsBySource.set(source, targets);
  }

  let top = Infinity;
  for (const { point } of claims.values()) top = Math.min(top, point.y);
  const placements = foundations.nodes
    .flatMap((node) => {
      const targets = [...(targetsBySource.get(node.id) ?? [])].sort();
      if (!targets.length) return [];
      const x = targets.reduce((sum, target) => sum + claims.get(target)!.point.x, 0) / targets.length;
      return [{ node, targets, point: { x, y: top - CANVAS_ROW_STEP } }];
    })
    .sort((a, b) => a.point.x - b.point.x || a.node.id.localeCompare(b.node.id));

  // Merge overlapping groups and center each over its own target positions.
  // Subtracting each card's minimum column offset reduces the spacing constraint
  // to keeping the group centers in ascending order.
  const groups: { first: number; size: number; sum: number }[] = [];
  placements.forEach(({ point }, index) => {
    const group = { first: index, size: 1, sum: point.x - index * CANVAS_COLUMN_STEP };
    let previous = groups.at(-1);
    while (previous && previous.sum / previous.size > group.sum / group.size) {
      groups.pop();
      group.first = previous.first;
      group.size += previous.size;
      group.sum += previous.sum;
      previous = groups.at(-1);
    }
    groups.push(group);
  });
  for (const { first, size, sum } of groups) {
    for (let index = first; index < first + size; index += 1) {
      placements[index]!.point.x = Math.round(sum / size + index * CANVAS_COLUMN_STEP);
    }
  }
  return placements;
}
