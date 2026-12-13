import { beforeAll, describe, expect, it } from "vitest";
import i18n, { loadLanguageResource } from "../i18n";
import { laneGroups, matchesSearch } from "./claimBoard";
import { domainFilter, domainName, domainOption } from "./domains";

const en = i18n.getFixedT("en");
const zh = i18n.getFixedT("zh-CN");

beforeAll(async () => {
  await loadLanguageResource("zh-CN");
});

describe("domain names", () => {
  it.each([
    ["lean-core", "Lean", "Lean"],
    ["flow", "Network flow", "网络流"],
    ["fixed-directed-max-flow", "Directed maximum flow", "有向图最大流"],
    ["graph-coloring", "Graph coloring", "图着色"],
    ["linear-program", "Linear programming", "线性规划"],
    ["semidefinite-program", "Semidefinite programming", "半定规划"],
  ] as const)("labels %s in both languages", (code, english, chinese) => {
    expect(domainName(en, code)).toBe(english);
    expect(domainName(zh, code)).toBe(chinese);
  });

  it("keeps custom names literal and distinguishes a missing domain", () => {
    for (const custom of ["My lab", "自定义", "other-domain", "sidebar.untitled", "constructor"]) {
      expect(domainName(zh, custom)).toBe(custom);
    }
    expect(domainName(en, null)).toBe("Uncategorized");
    expect(domainName(zh, "")).toBe("未分类");
  });

  it("keeps picker descriptions readable and reserves raw codes for search", () => {
    expect(domainOption(zh, "lean-core")).toEqual({ detail: "Lean", searchText: "lean-core" });
    expect(domainOption(zh, "graph-coloring")).toEqual({ detail: "图着色", searchText: "graph-coloring" });
    expect(domainOption(zh, null)).toEqual({ detail: undefined, searchText: undefined });
  });

  it("keeps old uncategorized links working unless a custom domain owns the same code", () => {
    expect(domainFilter("all", [""])).toBeNull();
    expect(domainFilter("domain:", [""])).toBe("");
    expect(domainFilter("domain:flow", ["flow"])).toBe("flow");
    for (const label of ["Uncategorized", "未分类"]) {
      expect(domainFilter("domain:" + label, [""])).toBe("");
      expect(domainFilter("domain:" + label, ["", label])).toBe(label);
    }
  });

  it("matches the displayed name and original code without changing the domain key", () => {
    const claim = { title: null, domain: "graph-coloring" };
    const label = domainName(zh, claim.domain);
    expect(matchesSearch(claim, "C1", "图着色", label)).toBe(true);
    expect(matchesSearch(claim, "C1", " GRAPH-COLORING ", label)).toBe(true);
    expect(matchesSearch(claim, "C1", "网络流", label)).toBe(false);
    expect(laneGroups([claim, { domain: "图着色" }]).map((group) => group.key)).toEqual(["graph-coloring", "图着色"]);
  });
});
