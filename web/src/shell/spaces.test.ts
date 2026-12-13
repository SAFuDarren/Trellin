import { describe, expect, it } from "vitest";
import i18n from "i18next";
import "../i18n";
import en from "../i18n/en.json";
import zhCN from "../i18n/zh-CN.json";
import { parseRoute, SECTIONS } from "./route";
import {
  currentEntry,
  destinationHref,
  entryHref,
  helpDestinations,
  openInDestinationLabel,
  paletteDestinations,
  SPACES,
  spaceOf,
  UTILITY_DESTINATIONS,
  UTILITY_SECTIONS,
} from "./spaces";

describe("navigation spaces (#289)", () => {
  it("puts every page in exactly one space or the rail foot", () => {
    for (const section of SECTIONS) {
      const spaces = SPACES.filter((space) => space.entries.some((entry) => entry.section === section));
      expect(spaces.length + (UTILITY_SECTIONS.includes(section) ? 1 : 0), section).toBe(1);
    }
  });

  it("gives no two entries the same destination", () => {
    const destinations = SPACES.flatMap((space) => space.entries.map(entryHref));
    expect(new Set(destinations).size).toBe(destinations.length);
  });

  it("keeps the rail to the agreed spaces", () => {
    expect(SPACES.map((space) => space.id)).toEqual(["home", "work", "chat", "team", "automation"]);
  });

  it("keeps Home focused on the map and gives Claims a place in Work", () => {
    expect(spaceOf("workbench")?.entries.map((entry) => entry.key)).toEqual(["map"]);
    expect(spaceOf("claims")?.id).toBe("work");
    // #326: Work opens on the claims board, so Claims comes first.
    expect(spaceOf("claims")?.entries.map((entry) => entry.key)).toEqual([
      "claims",
      "review",
      "research-issues",
      "agent-tasks",
      "results",
      "library",
      "learning",
    ]);
    expect(entryHref(spaceOf("claims")!.entries[0]!)).toBe("#claims");
  });

  it("finds the entry for every address, including sub-routes and old addresses", () => {
    const entry = (hash: string) => currentEntry(parseRoute(hash))?.key;
    expect(entry("#workbench")).toBe("map");
    expect(entry("#claims")).toBe("claims");
    expect(entry("#claims/board")).toBe("claims");
    expect(entry("#agent-work")).toBe("agent-tasks");
    expect(entry("#agent-work/activity")).toBe("agent-tasks");
    expect(entry("#agent-work/research-issues")).toBe("research-issues");
    expect(entry("#agent-work/research-issues/run/example")).toBe("research-issues");
    expect(entry("#agent-work/results")).toBe("results");
    expect(entry("#agent-work/results/evidence")).toBe("results");
    expect(entry("#claims/agent-work/waiting")).toBe("agent-tasks");
    expect(entry("#review/some-item")).toBe("review");
    expect(entry("#library")).toBe("library");
    expect(entry("#learning/claim/test/node/example")).toBe("learning");
    expect(spaceOf("progress")?.id).toBe("automation");
  });

  it("names Agent tasks one way in both catalogs (#294)", () => {
    expect(JSON.stringify(en)).not.toMatch(/Agent work/i);
    expect(JSON.stringify(zhCN)).not.toMatch(/Agent 派工|派工功能/);
    expect(en.agentWork.title).toBe(en.spaces.entries.agentTasks);
    expect(zhCN.agentWork.title).toBe(zhCN.spaces.entries.agentTasks);
  });

  it("gives Agent activity no panel entry: the drawer opens it and links to its full page (#294)", () => {
    const destinations = SPACES.flatMap((space) => space.entries.map(entryHref));
    expect(destinations).not.toContain("#agent-work/activity");
    expect(currentEntry(parseRoute("#agent-work/activity"))?.key).toBe("agent-tasks");
  });

  it("gives every space and panel entry a distinct label and Help description in English and Chinese (#289)", () => {
    const readKey = (catalog: Record<string, unknown>, path: string): string => {
      let node: unknown = catalog;
      for (const part of path.split(".")) {
        node = (node as Record<string, unknown>)[part];
      }
      if (typeof node !== "string" || !node.trim()) throw new Error(`Missing label ${path}`);
      return node.trim();
    };
    for (const catalog of [en, zhCN]) {
      const spaceLabels = SPACES.map((space) => readKey(catalog, space.labelKey));
      expect(new Set(spaceLabels).size).toBe(spaceLabels.length);
      const multiEntryLabels = SPACES.flatMap((space) =>
        space.entries.length > 1 ? space.entries.map((entry) => readKey(catalog, entry.labelKey)) : [],
      );
      expect(new Set(multiEntryLabels).size).toBe(multiEntryLabels.length);
      for (const label of multiEntryLabels) {
        expect(spaceLabels).not.toContain(label);
      }
      for (const space of SPACES) {
        expect(readKey(catalog, space.descriptionKey).length).toBeGreaterThan(0);
      }
      for (const utility of UTILITY_DESTINATIONS) {
        expect(readKey(catalog, utility.labelKey).length).toBeGreaterThan(0);
        expect(readKey(catalog, utility.descriptionKey).length).toBeGreaterThan(0);
      }
    }
  });

  it("exposes every rail destination in Help and the command palette (#282)", () => {
    i18n.addResourceBundle("zh-CN", "translation", zhCN, true, true);
    const helpHrefs = helpDestinations().map((space) => entryHref(space.entries[0]!));
    expect(helpHrefs).toEqual(SPACES.map((space) => entryHref(space.entries[0]!)));

    for (const language of ["en", "zh-CN"] as const) {
      const t = i18n.getFixedT(language);
      const palette = paletteDestinations(t);
      const paletteHrefs = new Set(palette.map((item) => item.href));
      for (const space of SPACES) {
        for (const entry of space.entries) {
          expect(paletteHrefs.has(entryHref(entry)), `${language}:${entry.key}`).toBe(true);
        }
      }
      for (const utility of UTILITY_DESTINATIONS) {
        expect(paletteHrefs.has(destinationHref(utility.section)), `${language}:${utility.id}`).toBe(true);
      }
    }
  });

  it("derives Open-in labels from the destination registry instead of Workbench (#282)", () => {
    i18n.addResourceBundle("zh-CN", "translation", zhCN, true, true);
    expect(openInDestinationLabel(i18n.getFixedT("en"), "map")).toBe(`Open in ${en.spaces.entries.map}`);
    expect(openInDestinationLabel(i18n.getFixedT("zh-CN"), "map")).toBe(`在${zhCN.spaces.entries.map}中打开`);
    expect(JSON.stringify(en)).not.toMatch(/Open in workbench/i);
    expect(JSON.stringify(zhCN)).not.toMatch(/在工作台中?打开/);
  });
});
