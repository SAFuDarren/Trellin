import { describe, expect, it } from "vitest";
import type { ProjectFoundation } from "../api/projectCanvas";
import { CANVAS_COLUMN_STEP, CANVAS_ROW_STEP } from "../workbench/projectCanvasLayout";
import { placeProjectCanvasFoundations } from "./projectCanvasFoundationLayout";

function foundation(id: string): ProjectFoundation {
  return {
    id,
    kind: "definition",
    title: id,
    status: "current",
    reference: { basis_version_id: id, version: 1, sha256: "a".repeat(64) },
  };
}

describe("Project canvas foundation layout", () => {
  it("shows shared versions once and uses only recorded edges to visible claims", () => {
    const shared = foundation("shared");
    const claims = new Map([
      ["left", { point: { x: 0, y: 40 } }],
      ["right", { point: { x: 320, y: 10 } }],
      ["earlier", { point: { x: 0, y: -60 } }],
    ]);
    const placed = placeProjectCanvasFoundations(
      {
        nodes: [shared, foundation("hidden"), foundation("orphan")],
        edges: [
          { source: shared.id, target: "right" },
          { source: shared.id, target: "right" },
          { source: shared.id, target: "left" },
          { source: shared.id, target: "invisible" },
          { source: "hidden", target: "invisible" },
          { source: "missing", target: "left" },
        ],
      },
      claims,
    );
    expect(placed).toEqual([{ node: shared, targets: ["left", "right"], point: { x: 160, y: -60 - CANVAS_ROW_STEP } }]);
    expect(claims.get("left")?.point).toEqual({ x: 0, y: 40 });
  });

  it("balances foundations with the same target without displacing other foundations", () => {
    const claims = new Map([
      ["cluster", { point: { x: 0, y: 0 } }],
      ["away", { point: { x: 800, y: 0 } }],
    ]);
    const placed = placeProjectCanvasFoundations(
      {
        nodes: ["b", "c", "a", "d"].map(foundation),
        edges: [
          { source: "a", target: "cluster" },
          { source: "b", target: "cluster" },
          { source: "c", target: "cluster" },
          { source: "d", target: "away" },
        ],
      },
      claims,
    );
    expect(placed.map(({ node, point }) => [node.id, point.x])).toEqual([
      ["a", -CANVAS_COLUMN_STEP],
      ["b", 0],
      ["c", CANVAS_COLUMN_STEP],
      ["d", 800],
    ]);
  });
});
