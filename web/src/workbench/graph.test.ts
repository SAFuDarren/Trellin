import { beforeAll, describe, expect, it } from "vitest";
import i18n, { loadLanguageResource } from "../i18n";
import { buildGraph, CARD, highlights, impactItems, layoutGraph, liveWork } from "./graph";
import { atlasShape } from "./atlas";
import { claimCode, modelName, nodeTitle, nodeTone, normalizeReferenceCode, prettyModel } from "./text";
import type { GraphSnapshot } from "./types";

const t = i18n.getFixedT("en");
const CLAIM = "11111111-1111-4111-8111-111111111111";
const snapshot: GraphSnapshot = {
  claim: { id: CLAIM, title: "Zero symmetry", status: "open", domain: "lean-core", statement_id: "s1" },
  focus_id: "lean:e",
  nodes: [
    { id: "goal:c", kind: "goal", title: "Original claim", status: "open" },
    {
      id: "item:h",
      kind: "hypothesis",
      title: "Assumption H1",
      status: "confirmed",
      reference: { basis_version_id: "h1" },
    },
    { id: "local-lemma:r", kind: "reduction", title: "Checked reduction 1", status: "planned" },
    { id: "obligation:r:1", kind: "obligation", title: "Proof obligation 1", status: "verified" },
    { id: "obligation:r:2", kind: "obligation", title: "Proof obligation 2", status: "open" },
    {
      id: "lean:e",
      kind: "evidence",
      status: "awaiting_review",
      citation: "FirstProof.reverseZeroAdd",
      reference: { evidence_id: "e1" },
    },
  ],
  edges: [
    { source: "lean:e", target: "goal:c", kind: "actual" },
    { source: "local-lemma:r", target: "goal:c", kind: "planned" },
    { source: "obligation:r:1", target: "local-lemma:r", kind: "planned" },
    { source: "obligation:r:2", target: "local-lemma:r", kind: "planned" },
    { source: "item:h", target: "lean:e", kind: "actual" },
    { source: "item:h", target: "obligation:r:1", kind: "actual" },
    { source: "item:h", target: "item:h", kind: "actual" },
  ],
  blockers: [{ node_id: "obligation:r:2", reason: "cannot derive" }],
};

describe("graph model", () => {
  const graph = buildGraph(snapshot);

  beforeAll(async () => {
    await loadLanguageResource("zh-CN");
  });

  it("drops self-loops and ranks dependencies below what uses them", () => {
    expect(graph.edges).toHaveLength(6);
    expect(graph.levels[0]).toEqual(
      ["item:h", "obligation:r:2"].sort((a, b) => graph.levels[0]!.indexOf(a) - graph.levels[0]!.indexOf(b)),
    );
    expect(graph.levels.at(-1)).toEqual(["goal:c"]);
    const layout = layoutGraph(graph, new Map());
    expect(layout.points.get("goal:c")!.y).toBe(CARD.pad);
    expect(layout.points.get("item:h")!.y).toBeGreaterThan(layout.points.get("lean:e")!.y);
    expect(layout.paths.size).toBe(6);
  });

  it("spaces different card sizes and distributes edge ports along opposing edges", () => {
    const sizes = new Map([
      ["goal:c", { width: 290, height: 180 }],
      ["lean:e", { width: 225, height: 100 }],
    ]);
    const layout = layoutGraph(graph, sizes);
    const root = layout.points.get("goal:c")!;
    const child = layout.points.get("lean:e")!;
    const firstDependency = layout.points.get(graph.levels.at(-2)![0]!)!;
    expect(firstDependency.y).toBe(root.y + 180 + CARD.verticalGap);
    expect(layout.width).toBeGreaterThanOrEqual(root.x + 290 + CARD.pad);
    for (const nodes of graph.levels) {
      for (let i = 1; i < nodes.length; i += 1) {
        const previous = nodes[i - 1]!;
        const next = nodes[i]!;
        expect(layout.points.get(next)!.x - layout.points.get(previous)!.x).toBeGreaterThanOrEqual(
          (sizes.get(previous)?.width ?? CARD.width) + CARD.horizontalGap,
        );
      }
    }
    const leanToGoal = graph.edges.find(({ source, target }) => source === "lean:e" && target === "goal:c")!;
    const lemmaToGoal = graph.edges.find(({ source, target }) => source === "local-lemma:r" && target === "goal:c")!;
    const leanPath = layout.paths.get(leanToGoal.key)!;
    const lemmaPath = layout.paths.get(lemmaToGoal.key)!;
    // Single outgoing edge leaves from card centre; multi-rank edge routes through a dummy channel;
    // the two incoming edges into goal:c land on distinct spread ports along its bottom edge.
    expect(leanPath).toMatch(new RegExp(`^M ${child.x + 112.5} ${child.y} C .* L .* ${root.y + 180}$`));
    const endX = (path: string) => Number(path.trim().split(/\s+/).at(-2));
    expect(endX(leanPath)).not.toBe(endX(lemmaPath));
    expect(endX(leanPath)).toBeGreaterThan(root.x);
    expect(endX(leanPath)).toBeLessThan(root.x + 290);
    expect(endX(lemmaPath)).toBeGreaterThan(root.x);
    expect(endX(lemmaPath)).toBeLessThan(root.x + 290);
  });

  it("names numbered nodes and evidence in the current language", () => {
    expect(nodeTitle(t, graph.nodes.get("obligation:r:1")!)).toBe("Proof obligation 1");
    expect(nodeTitle(i18n.getFixedT("zh-CN"), graph.nodes.get("obligation:r:1")!)).toBe("证明义务 1");
    expect(nodeTitle(t, graph.nodes.get("lean:e")!)).toBe("reverseZeroAdd");
  });

  it("keeps the same layout and codes when the visible titles change language", () => {
    const obligation = "obligation:r:1";
    const evidence = "lean:e";
    const siblingSnapshot: GraphSnapshot = {
      ...snapshot,
      nodes: [
        { ...snapshot.nodes[0]!, code: "ZS-12" },
        snapshot.nodes.find(({ id }) => id === obligation)!,
        snapshot.nodes.find(({ id }) => id === evidence)!,
      ],
      edges: [
        { source: obligation, target: "goal:c", kind: "planned" },
        { source: evidence, target: "goal:c", kind: "actual" },
      ],
    };
    const sizes = new Map([[obligation, { width: 300, height: 96 }]]);
    const describeGraph = (language: "en" | "zh-CN") => {
      const translate = i18n.getFixedT(language);
      const graph = buildGraph(siblingSnapshot);
      return {
        title: nodeTitle(translate, graph.nodes.get(obligation)!),
        order: graph.order,
        layout: layoutGraph(graph, sizes),
        codes: graph.codes,
      };
    };
    const en = describeGraph("en");
    const zh = describeGraph("zh-CN");

    expect(en.title).toBe("Proof obligation 1");
    expect(zh.title).toBe("证明义务 1");
    expect(zh.order).toEqual(en.order);
    expect(zh.layout).toEqual(en.layout);
    expect(zh.codes).toEqual(en.codes);
    expect(en.codes.get("goal:c")).toBe("ZS-12");
    expect(en.codes.get(obligation)).toBe("ZS-02");
    expect(en.codes.get(evidence)).toBe("ZS-03");
  });

  it("gives tones that match the review states", () => {
    expect(nodeTone(graph.nodes.get("lean:e")!, false)).toBe("review");
    expect(nodeTone(graph.nodes.get("item:h")!, false)).toBe("");
    expect(nodeTone(graph.nodes.get("obligation:r:2")!, true)).toBe("bad");
    expect(nodeTone(graph.nodes.get("goal:c")!, false)).toBe("open");
  });

  it("highlights the selected node's dependency chain and the reduction it feeds", () => {
    const lit = highlights(graph, "proof", "obligation:r:1", null, new Map());
    expect([...lit.nodes].sort()).toEqual(
      ["goal:c", "item:h", "local-lemma:r", "obligation:r:1", "obligation:r:2"].sort(),
    );
  });

  it("counts each affected record once, excluding the premise being previewed", () => {
    const affected = impactItems(
      graph,
      {
        affected: [
          { id: "evidence:e1", kind: "evidence", relation: "direct" },
          { id: "lean:e", kind: "evidence", relation: "indirect" },
          { id: "goal:other-claim", kind: "goal", relation: "direct" },
        ],
        scope: [{ id: "item:h", kind: "hypothesis" }],
      },
      "item:h",
    );
    expect([...affected.keys()]).toEqual(["lean:e", "goal:other-claim"]);
    expect(affected.get("lean:e")?.relation).toBe("direct");
    const lit = highlights(graph, "impact", "item:h", "item:h", affected);
    expect(lit.nodes.has("lean:e")).toBe(true);
    expect([...lit.edges].map((edge) => edge.key)).toHaveLength(1);
  });

  it("counts live work per node with recorded harness and model names", () => {
    const work = liveWork(
      t,
      graph,
      {
        claim_id: CLAIM,
        activity: [
          {
            id: "1",
            kind: "model",
            state: "running",
            node_id: "obligation:r:2",
            provider: "codex-cli",
            model: "gpt-5-codex",
          },
          {
            id: "2",
            kind: "model",
            state: "running",
            node_id: "obligation:r:2",
            provider: "codex-cli",
            model: "gpt-5-codex",
          },
          { id: "3", kind: "lean", state: "queued", node_id: "missing", fallback_node_id: "goal:c" },
          { id: "4", kind: "lean", state: "succeeded", node_id: "goal:c" },
        ],
      },
      false,
    );
    expect(work.running).toBe(2);
    expect(work.queued).toBe(1);
    expect(work.byNode.get("obligation:r:2")!.running.get("Codex · GPT-5 Codex")).toBe(2);
    expect(work.byNode.get("goal:c")!.queued.get("Lean check")).toBe(1);
  });
});

describe("atlas", () => {
  it("places every claim's nodes and marks the current claim", () => {
    const shape = atlasShape(
      [
        {
          id: "a",
          title: "A",
          domain: null,
          status: "open",
          nodes: [
            { id: "g", kind: "goal" },
            { id: "x", kind: "local_lemma" },
          ],
          edges: [["x", "g"]],
        },
        { id: "b", title: "B", domain: null, status: "open", nodes: [{ id: "g2", kind: "goal" }], edges: [] },
      ],
      "a",
    );
    expect(shape.nodeCount).toBe(3);
    expect(shape.groups.find((group) => group.claimId === "a")!.current).toBe(true);
    expect(shape.here).not.toBeNull();
    expect(shape.keys.map((key) => key.claimId)).toEqual(["a", "b"]);
  });

  it.each([1, 12])("keeps %i root-only claims distinguishable", (count) => {
    const claims = Array.from({ length: count }, (_, index) => ({
      id: `c${index}`,
      title: `C${index}`,
      domain: null,
      status: "open",
      nodes: [{ id: `g${index}`, kind: "goal" }],
      edges: [] as [string, string][],
    }));
    const roots = atlasShape(claims, "c0").groups.map((group) => group.dots[0]!);
    expect(roots).toHaveLength(count);
    for (const [x, y] of roots) expect(Math.hypot(x - 100, y - 75)).toBeGreaterThanOrEqual(30);
    for (const [index, [x, y, r]] of roots.entries()) {
      for (const [ox, oy, or] of roots.slice(index + 1))
        expect(Math.hypot(x - ox, y - oy)).toBeGreaterThan(3 * (r + or));
    }
  });

  it("spreads root-only claims apart instead of drawing a small ring (#154)", () => {
    const claims = Array.from({ length: 3 }, (_, index) => ({
      id: `c${index}`,
      title: `C${index}`,
      domain: null,
      status: "open",
      nodes: [{ id: `g${index}`, kind: "goal" }],
      edges: [] as [string, string][],
    }));
    const shape = atlasShape(claims, "c1");
    const roots = shape.groups.map((group) => group.dots[0]!);
    const centre = { x: 100, y: 75 };
    for (const [x, y] of roots) expect(Math.hypot(x - centre.x, y - centre.y)).toBeGreaterThanOrEqual(30);
    for (const [index, [x, y]] of roots.entries()) {
      for (const [ox, oy] of roots.slice(index + 1)) expect(Math.hypot(x - ox, y - oy)).toBeGreaterThan(40);
    }
    // The dashed marker surrounds the selected claim's own dot.
    const [sx, sy] = roots[1]!;
    expect(Math.hypot(shape.here!.x - sx, shape.here!.y - sy)).toBeLessThan(0.01);
  });

  it("keeps the established radii once a claim has recorded steps", () => {
    const shape = atlasShape(
      [
        {
          id: "a",
          title: "A",
          domain: null,
          status: "open",
          nodes: [
            { id: "g", kind: "goal" },
            { id: "x", kind: "local_lemma" },
          ],
          edges: [["x", "g"]],
        },
        { id: "b", title: "B", domain: null, status: "open", nodes: [{ id: "g2", kind: "goal" }], edges: [] },
      ],
      "a",
    );
    const radius = ([x, y]: number[]) => Math.hypot(x! - 100, y! - 75);
    const [root, step] = shape.groups[0]!.dots;
    expect(radius(root!)).toBeCloseTo(10);
    expect(radius(step!)).toBeCloseTo(28);
  });
});

describe("codes and agent names", () => {
  it("numbers nodes from the claim down, with the claim's initials", () => {
    const graph = buildGraph(snapshot);
    expect(graph.codes.get("goal:c")).toBe("ZS-01");
    expect(new Set(graph.codes.values()).size).toBe(snapshot.nodes.length);
  });

  it("uses only durable node codes when the claim has a server code", () => {
    const graph = buildGraph({
      ...snapshot,
      claim: { ...snapshot.claim, code: "FLT" },
      nodes: snapshot.nodes.map((node) => (node.id === "goal:c" ? { ...node, code: "FLT-00" } : node)),
    });
    expect(graph.codes.get("goal:c")).toBe("FLT-00");
    expect(graph.codes.has("local-lemma:r")).toBe(false);
  });

  it("derives claim codes from titles, with a fallback for titles without Latin words", () => {
    expect(claimCode({ id: "x", title: "Fermat's Last Theorem" })).toBe("FLT");
    expect(claimCode({ id: "x", title: "Sums of two squares" })).toBe("STS");
    expect(claimCode({ id: "abcdef12-0000", title: "自然数加零的对称性" })).toBe("CABC");
  });

  it("does not expand a non-ASCII letter into a valid reference code", () => {
    expect(normalizeReferenceCode(" flow-09 ")).toBe("FLOW-09");
    expect(normalizeReferenceCode("ß-09")).toBe("ß-09");
  });

  it("names agents by model and effort", () => {
    expect(prettyModel("gpt-6.2-sol")).toBe("GPT-6.2 Sol");
    expect(prettyModel("gpt-5-codex")).toBe("GPT-5 Codex");
    expect(prettyModel("claude-opus-5-5")).toBe("Claude Opus 5.5");
    expect(prettyModel("Qwen 3 Max")).toBe("Qwen 3 Max");
    expect(modelName(t, { provider: "codex-cli", model: "gpt-6.2-sol", effort: "xhigh" })).toBe("GPT-6.2 Sol xhigh");
    expect(modelName(t, { provider: "codex-cli" })).toBe("Codex");
  });
});

type GeometricPoint = { x: number; y: number };
type Box = { left: number; right: number; top: number; bottom: number };

function sampleSvgPath(d: string, steps = 24): GeometricPoint[] {
  const tokens = d.match(/[MLC]|-?\d+(?:\.\d+)?/g) ?? [];
  const points: GeometricPoint[] = [];
  let i = 0;
  let cur: GeometricPoint = { x: 0, y: 0 };
  while (i < tokens.length) {
    const cmd = tokens[i++];
    if (cmd === "M" || cmd === "L") {
      cur = { x: Number(tokens[i++]), y: Number(tokens[i++]) };
      points.push(cur);
    } else if (cmd === "C") {
      const p0 = cur;
      const p1 = { x: Number(tokens[i++]), y: Number(tokens[i++]) };
      const p2 = { x: Number(tokens[i++]), y: Number(tokens[i++]) };
      const p3 = { x: Number(tokens[i++]), y: Number(tokens[i++]) };
      for (let s = 1; s <= steps; s += 1) {
        const tVal = s / steps;
        const mt = 1 - tVal;
        points.push({
          x: mt * mt * mt * p0.x + 3 * mt * mt * tVal * p1.x + 3 * mt * tVal * tVal * p2.x + tVal * tVal * tVal * p3.x,
          y: mt * mt * mt * p0.y + 3 * mt * mt * tVal * p1.y + 3 * mt * tVal * tVal * p2.y + tVal * tVal * tVal * p3.y,
        });
      }
      cur = p3;
    }
  }
  return points;
}

function orient2d(a: GeometricPoint, b: GeometricPoint, c: GeometricPoint): number {
  return (b.x - a.x) * (c.y - a.y) - (b.y - a.y) * (c.x - a.x);
}

function segmentsProperlyIntersect(
  a: GeometricPoint,
  b: GeometricPoint,
  c: GeometricPoint,
  d: GeometricPoint,
): boolean {
  const eps = 1e-4;
  if (
    Math.max(a.x, b.x) <= Math.min(c.x, d.x) + eps ||
    Math.max(c.x, d.x) <= Math.min(a.x, b.x) + eps ||
    Math.max(a.y, b.y) <= Math.min(c.y, d.y) + eps ||
    Math.max(c.y, d.y) <= Math.min(a.y, b.y) + eps
  ) {
    return false;
  }
  const o1 = orient2d(a, b, c);
  const o2 = orient2d(a, b, d);
  const o3 = orient2d(c, d, a);
  const o4 = orient2d(c, d, b);
  return ((o1 > eps && o2 < -eps) || (o1 < -eps && o2 > eps)) && ((o3 > eps && o4 < -eps) || (o3 < -eps && o4 > eps));
}

function segmentIntersectsBox(a: GeometricPoint, b: GeometricPoint, box: Box): boolean {
  const left = box.left + 0.5;
  const right = box.right - 0.5;
  const top = box.top + 0.5;
  const bottom = box.bottom - 0.5;
  if (left >= right || top >= bottom) return false;
  let t0 = 0;
  let t1 = 1;
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const checks: [number, number][] = [
    [-dx, a.x - left],
    [dx, right - a.x],
    [-dy, a.y - top],
    [dy, bottom - a.y],
  ];
  for (const [p, q] of checks) {
    if (Math.abs(p) < 1e-9) {
      if (q < 0) return false;
    } else {
      const r = q / p;
      if (p < 0) {
        if (r > t1) return false;
        if (r > t0) t0 = r;
      } else {
        if (r < t0) return false;
        if (r < t1) t1 = r;
      }
    }
  }
  return t0 <= t1;
}

function measureGraphLayout(
  snap: GraphSnapshot,
  sizes: ReadonlyMap<string, { width: number; height: number }> = new Map(),
) {
  const built = buildGraph(snap);
  const laid = layoutGraph(built, sizes);
  const boxes = new Map<string, Box>();
  for (const [id, pt] of laid.points) {
    const size = sizes.get(id) ?? CARD;
    boxes.set(id, { left: pt.x, right: pt.x + size.width, top: pt.y, bottom: pt.y + size.height });
  }
  let nodeOverlaps = 0;
  const ids = [...boxes.keys()];
  for (let i = 0; i < ids.length; i += 1) {
    const a = boxes.get(ids[i]!)!;
    for (let j = i + 1; j < ids.length; j += 1) {
      const b = boxes.get(ids[j]!)!;
      if (a.left < b.right && a.right > b.left && a.top < b.bottom && a.bottom > b.top) nodeOverlaps += 1;
    }
  }
  const polylines = built.edges.map((edge) => ({
    edge,
    pts: sampleSvgPath(laid.paths.get(edge.key) ?? ""),
  }));
  let edgeNodeOverlaps = 0;
  for (const { edge, pts } of polylines) {
    for (const [id, box] of boxes) {
      if (id === edge.source || id === edge.target) continue;
      for (let k = 1; k < pts.length; k += 1) {
        if (segmentIntersectsBox(pts[k - 1]!, pts[k]!, box)) {
          edgeNodeOverlaps += 1;
          break;
        }
      }
    }
  }
  let edgeCrossings = 0;
  for (let i = 0; i < polylines.length; i += 1) {
    const e1 = polylines[i]!;
    for (let j = i + 1; j < polylines.length; j += 1) {
      const e2 = polylines[j]!;
      let crossed = false;
      for (let a = 1; a < e1.pts.length && !crossed; a += 1) {
        for (let b = 1; b < e2.pts.length; b += 1) {
          if (segmentsProperlyIntersect(e1.pts[a - 1]!, e1.pts[a]!, e2.pts[b - 1]!, e2.pts[b]!)) {
            crossed = true;
            break;
          }
        }
      }
      if (crossed) edgeCrossings += 1;
    }
  }
  const portHits = new Map<string, number>();
  for (const { pts } of polylines) {
    if (pts.length < 2) continue;
    const startKey = `s:${Math.round(pts[0]!.x)},${Math.round(pts[0]!.y)}`;
    const endKey = `e:${Math.round(pts.at(-1)!.x)},${Math.round(pts.at(-1)!.y)}`;
    portHits.set(startKey, (portHits.get(startKey) ?? 0) + 1);
    portHits.set(endKey, (portHits.get(endKey) ?? 0) + 1);
  }
  const bundledPorts = [...portHits.values()].filter((count) => count > 1).length;
  return { built, laid, nodeOverlaps, edgeNodeOverlaps, edgeCrossings, bundledPorts };
}

function fixture7Snapshot(): GraphSnapshot {
  const H1 = "33333333-3333-4333-8333-333333333333";
  const LIB = "44444444-4444-4444-8444-444444444444";
  const ROUTE = "55555555-5555-4555-8555-555555555555";
  const EVID = "66666666-6666-4666-8666-666666666666";
  return {
    claim: { id: CLAIM, title: "Zero symmetry", status: "open", domain: "lean-core", statement_id: "s1" },
    focus_id: `lean:${EVID}`,
    nodes: [
      { id: `goal:${CLAIM}`, kind: "goal", title: "Original claim", status: "open" },
      { id: `item:${H1}`, kind: "hypothesis", title: "Assumption H1", status: "confirmed" },
      { id: `item:${LIB}`, kind: "library", title: "Nat.add_zero", status: "available" },
      { id: `local-lemma:${ROUTE}`, kind: "reduction", title: "Checked reduction 1", status: "planned" },
      { id: `obligation:${ROUTE}:1`, kind: "obligation", title: "Proof obligation 1", status: "verified" },
      { id: `obligation:${ROUTE}:2`, kind: "obligation", title: "Proof obligation 2", status: "open" },
      { id: `lean:${EVID}`, kind: "evidence", title: "Lean goal", status: "awaiting_review" },
    ],
    edges: [
      { source: `lean:${EVID}`, target: `goal:${CLAIM}`, kind: "actual" },
      { source: `local-lemma:${ROUTE}`, target: `goal:${CLAIM}`, kind: "planned" },
      { source: `obligation:${ROUTE}:1`, target: `local-lemma:${ROUTE}`, kind: "planned" },
      { source: `obligation:${ROUTE}:2`, target: `local-lemma:${ROUTE}`, kind: "planned" },
      { source: `item:${H1}`, target: `lean:${EVID}`, kind: "actual" },
      { source: `item:${H1}`, target: `obligation:${ROUTE}:1`, kind: "actual" },
      { source: `item:${LIB}`, target: `obligation:${ROUTE}:2`, kind: "scope" },
    ],
  };
}

function fixture55Snapshot(): GraphSnapshot {
  const nodes: GraphSnapshot["nodes"] = Array.from({ length: 55 }, (_, i) => ({
    id: `n2:${i}`,
    kind: i === 0 ? "goal" : "local_lemma",
    title: `Node ${i}`,
    status: "open",
  }));
  const edges: GraphSnapshot["edges"] = Array.from({ length: 54 }, (_, k) => {
    const i = k + 1;
    return { source: `n2:${i}`, target: `n2:${Math.floor((i - 1) / 3)}`, kind: "actual" as const };
  });
  return {
    claim: {
      id: "aaaaaaaa-0000-4000-8000-000000000002",
      title: "Parity of consecutive product",
      status: "open",
      domain: "lean-core",
    },
    nodes,
    edges,
  };
}

function fixture55DagSnapshot(): GraphSnapshot {
  const base = fixture55Snapshot();
  const extraEdges: GraphSnapshot["edges"] = [
    { source: "n2:40", target: "n2:4", kind: "actual" },
    { source: "n2:41", target: "n2:1", kind: "actual" },
    { source: "n2:45", target: "n2:5", kind: "planned" },
    { source: "n2:50", target: "n2:2", kind: "actual" },
    { source: "n2:54", target: "n2:3", kind: "scope" },
    { source: "n2:20", target: "n2:1", kind: "actual" },
    { source: "n2:25", target: "n2:2", kind: "planned" },
    { source: "n2:30", target: "n2:3", kind: "actual" },
    { source: "n2:14", target: "n2:0", kind: "actual" },
    { source: "n2:18", target: "n2:4", kind: "actual" },
    { source: "n2:22", target: "n2:6", kind: "actual" },
    { source: "n2:28", target: "n2:8", kind: "actual" },
    { source: "n2:35", target: "n2:10", kind: "actual" },
    { source: "n2:48", target: "n2:12", kind: "actual" },
    { source: "n2:52", target: "n2:7", kind: "scope" },
  ];
  return { ...base, nodes: [base.nodes[0]!, ...base.nodes.slice(1).reverse()], edges: [...base.edges, ...extraEdges] };
}

describe("proof graph layout quality invariants (#224)", () => {
  it("keeps 0 node overlaps, 0 edge-node overlaps, 0 bundled ports, and recorded crossing bounds on 7- and 55-node fixtures", () => {
    const f7 = measureGraphLayout(fixture7Snapshot());
    expect(f7.nodeOverlaps).toBe(0);
    expect(f7.edgeNodeOverlaps).toBe(0);
    expect(f7.edgeCrossings).toBe(0);
    expect(f7.bundledPorts).toBe(0);

    const f55 = measureGraphLayout(fixture55Snapshot());
    expect(f55.nodeOverlaps).toBe(0);
    expect(f55.edgeNodeOverlaps).toBe(0);
    expect(f55.edgeCrossings).toBe(0);
    expect(f55.bundledPorts).toBe(0);

    const f55Dag = measureGraphLayout(fixture55DagSnapshot());
    expect(f55Dag.nodeOverlaps).toBe(0);
    expect(f55Dag.edgeNodeOverlaps).toBe(0);
    // Recorded baseline: 167 crossings before #224, 67 after.
    expect(f55Dag.edgeCrossings).toBeLessThanOrEqual(67);
    expect(f55Dag.bundledPorts).toBe(0);
  });

  it("avoids edge-node overlaps even when saved card sizes mix tall and short cards in the same rank", () => {
    const f7 = fixture7Snapshot();
    const mixedSizes = new Map([
      ["local-lemma:55555555-5555-4555-8555-555555555555", { width: 320, height: 220 }],
      ["lean:66666666-6666-4666-8666-666666666666", { width: 160, height: 64 }],
      ["obligation:55555555-5555-4555-8555-555555555555:1", { width: 280, height: 150 }],
    ]);
    const measured = measureGraphLayout(f7, mixedSizes);
    expect(measured.nodeOverlaps).toBe(0);
    expect(measured.edgeNodeOverlaps).toBe(0);
    expect(measured.edgeCrossings).toBe(0);
    expect(measured.bundledPorts).toBe(0);
  });

  it("keeps layout identical when a node's status or localized title changes", () => {
    const base = fixture7Snapshot();
    const statusChanged: GraphSnapshot = {
      ...base,
      nodes: base.nodes.map((node) =>
        node.id.startsWith("obligation:") ? { ...node, status: "verified", title: "证明义务 · 已验证" } : node,
      ),
    };
    const baseLayout = layoutGraph(buildGraph(base), new Map());
    const changedLayout = layoutGraph(buildGraph(statusChanged), new Map());
    expect(changedLayout).toEqual(baseLayout);
  });
});
