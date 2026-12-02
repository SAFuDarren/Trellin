import { describe, expect, it } from "vitest";
import type { ProjectClaim } from "../api/projectCanvas";
import {
  CANVAS_CARD_HEIGHT,
  CANVAS_CARD_WIDTH,
  CANVAS_COLUMN_STEP,
  CANVAS_ROW_STEP,
  layoutProjectCanvasClaims,
} from "./projectCanvasLayout";

function claim(id: string, uses?: string[]): ProjectClaim {
  return { id, title: `Claim ${id}`, status: "open", domain: "lean-core", uses };
}

describe("Project canvas default derivation layout", () => {
  it("places prerequisites above consequences and siblings side by side on a DAG", () => {
    const positions = layoutProjectCanvasClaims(
      [
        claim("d-corollary", ["b-lemma-1", "c-lemma-2"]),
        claim("b-lemma-1", ["a-axiom"]),
        claim("c-lemma-2", ["a-axiom"]),
        claim("a-axiom", []),
      ],
      {},
    );

    const axiom = positions.get("a-axiom")!;
    const lemma1 = positions.get("b-lemma-1")!;
    const lemma2 = positions.get("c-lemma-2")!;
    const corollary = positions.get("d-corollary")!;

    expect(axiom.y).toBe(0);
    expect(lemma1.y).toBe(CANVAS_ROW_STEP);
    expect(lemma2.y).toBe(CANVAS_ROW_STEP);
    expect(corollary.y).toBe(CANVAS_ROW_STEP * 2);
    expect(lemma1.x).not.toBe(lemma2.x);
    expect(Math.abs(lemma2.x - lemma1.x)).toBe(CANVAS_COLUMN_STEP);
    expect(axiom.x).toBe(CANVAS_COLUMN_STEP / 2);
    expect(corollary.x).toBe(CANVAS_COLUMN_STEP / 2);
  });

  it("places multi-hop dependencies below their deepest prerequisite", () => {
    const positions = layoutProjectCanvasClaims(
      [claim("c-final", ["a-base", "b-middle"]), claim("b-middle", ["a-base"]), claim("a-base", [])],
      {},
    );

    expect(positions.get("a-base")!.y).toBe(0);
    expect(positions.get("b-middle")!.y).toBe(CANVAS_ROW_STEP);
    expect(positions.get("c-final")!.y).toBe(CANVAS_ROW_STEP * 2);
  });

  it("preserves manually saved positions and avoids overlapping new unpositioned cards", () => {
    const saved = { "b-lemma": { x: 0, y: CANVAS_ROW_STEP } };
    const positions = layoutProjectCanvasClaims(
      [claim("a-base", []), claim("b-lemma", ["a-base"]), claim("c-sibling", ["a-base"])],
      saved,
    );

    expect(positions.get("b-lemma")).toEqual(saved["b-lemma"]);
    const sibling = positions.get("c-sibling")!;
    const overlapsSaved =
      Math.abs(sibling.x - saved["b-lemma"].x) < CANVAS_CARD_WIDTH &&
      Math.abs(sibling.y - saved["b-lemma"].y) < CANVAS_CARD_HEIGHT;
    expect(overlapsSaved).toBe(false);
  });

  it("falls back to the deterministic grid when no claims have recorded dependencies", () => {
    const positions = layoutProjectCanvasClaims([claim("c"), claim("a"), claim("b"), claim("d")], {});
    expect(positions.get("a")).toEqual({ x: 0, y: 0 });
    expect(positions.get("b")).toEqual({ x: CANVAS_COLUMN_STEP, y: 0 });
    expect(positions.get("c")).toEqual({ x: 0, y: CANVAS_ROW_STEP });
    expect(positions.get("d")).toEqual({ x: CANVAS_COLUMN_STEP, y: CANVAS_ROW_STEP });
  });

  it("handles cyclic or self-referential uses without hanging or overlapping", () => {
    const positions = layoutProjectCanvasClaims(
      [claim("a", ["a", "b"]), claim("b", ["a"]), claim("c", ["unknown-claim"])],
      {},
    );
    const points = [...positions.values()];
    expect(points).toHaveLength(3);
    for (let i = 0; i < points.length; i += 1) {
      for (let j = i + 1; j < points.length; j += 1) {
        const collides =
          Math.abs(points[i]!.x - points[j]!.x) < CANVAS_CARD_WIDTH &&
          Math.abs(points[i]!.y - points[j]!.y) < CANVAS_CARD_HEIGHT;
        expect(collides).toBe(false);
      }
    }
  });
});
