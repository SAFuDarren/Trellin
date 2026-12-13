// #289 & #282: single destination registry for the rail, Help, Command Palette, and "Open in …" actions.
// Every page belongs to exactly one space (or UTILITY_DESTINATIONS). Adding, renaming, or removing a destination happens here.
import type { TFunction } from "i18next";
import { href, parseRoute, type Route, type Section } from "./route";

export type SpaceId = "home" | "work" | "chat" | "team" | "automation";
export type SpaceBadgeSource = "running" | "waiting";

export type SpaceEntry = {
  key: string;
  section: Section;
  /** The sub-route this entry opens. Other sub-routes of the same section belong to `owns`. */
  sub?: string;
  labelKey: string;
  icon?: string;
};

export type Space = {
  id: SpaceId;
  labelKey: string;
  icon: string;
  descriptionKey: string;
  badgeSource?: SpaceBadgeSource;
  entries: SpaceEntry[];
};

export type UtilityDestination = {
  id: "help" | "settings";
  section: "help" | "settings";
  labelKey: string;
  icon: string;
  descriptionKey: string;
};

export const SPACES: Space[] = [
  {
    id: "home",
    labelKey: "spaces.home",
    icon: "workbench",
    descriptionKey: "help.spaces.home",
    entries: [{ key: "map", section: "workbench", labelKey: "spaces.entries.map", icon: "workbench" }],
  },
  {
    id: "work",
    labelKey: "spaces.work",
    icon: "work",
    descriptionKey: "help.spaces.work",
    badgeSource: "waiting",
    entries: [
      // #326: Work opens on the claims board.
      { key: "claims", section: "claims", labelKey: "spaces.entries.claims", icon: "claims" },
      { key: "review", section: "review", labelKey: "spaces.entries.review", icon: "review" },
      {
        key: "research-issues",
        section: "agent-work",
        sub: "research-issues",
        labelKey: "spaces.entries.researchIssues",
        icon: "work",
      },
      { key: "agent-tasks", section: "agent-work", labelKey: "spaces.entries.agentTasks", icon: "work" },
      { key: "results", section: "agent-work", sub: "results", labelKey: "spaces.entries.results", icon: "proof" },
      { key: "library", section: "library", labelKey: "spaces.entries.library", icon: "library" },
      { key: "learning", section: "learning", labelKey: "spaces.entries.learning", icon: "library" },
    ],
  },
  {
    id: "chat",
    labelKey: "spaces.chat",
    icon: "chat",
    descriptionKey: "help.spaces.chat",
    entries: [{ key: "chat", section: "chat", labelKey: "spaces.chat", icon: "chat" }],
  },
  {
    id: "team",
    labelKey: "spaces.team",
    icon: "team",
    descriptionKey: "help.spaces.team",
    badgeSource: "running",
    entries: [{ key: "team", section: "team", labelKey: "spaces.team", icon: "team" }],
  },
  {
    id: "automation",
    labelKey: "spaces.automation",
    icon: "progress",
    descriptionKey: "help.spaces.automation",
    entries: [{ key: "automation", section: "progress", labelKey: "spaces.automation", icon: "progress" }],
  },
];

/** Sections reached from the rail foot rather than a space. */
export const UTILITY_DESTINATIONS: readonly UtilityDestination[] = [
  { id: "help", section: "help", labelKey: "rail.help", icon: "help", descriptionKey: "help.spaces.help" },
  {
    id: "settings",
    section: "settings",
    labelKey: "rail.settings",
    icon: "settings",
    descriptionKey: "help.spaces.settings",
  },
];

export const UTILITY_SECTIONS: Section[] = UTILITY_DESTINATIONS.map((entry) => entry.section);

/** Canonical URL hash for any registered destination section and optional sub-path. */
export function destinationHref(section: Section, sub = ""): string {
  return href(section, sub);
}

export function entryHref(entry: SpaceEntry): string {
  return destinationHref(entry.section, entry.sub);
}

export function destinationEntry(key: string): SpaceEntry | undefined {
  for (const space of SPACES) {
    const found = space.entries.find((entry) => entry.key === key);
    if (found) return found;
  }
  return undefined;
}

/** Label for buttons that open an item in a registered destination (for example, "Open in Project map"). */
export function openInDestinationLabel(t: TFunction, key = "map"): string {
  const entry = destinationEntry(key);
  const destination = entry ? t(entry.labelKey) : key;
  return t("common.openIn", { destination });
}

/** Destinations listed in Help's "Where to work" overview, in rail order. */
export function helpDestinations(): readonly Space[] {
  return SPACES;
}

export type PaletteDestination = {
  id: string;
  href: string;
  section: Section;
  sub?: string;
  label: string;
  detail?: string;
  icon: string;
  searchText: string;
};

/** Every destination registered in SPACES and UTILITY_DESTINATIONS, formatted for the command palette. */
export function paletteDestinations(t: TFunction): PaletteDestination[] {
  const list: PaletteDestination[] = [];
  for (const space of SPACES) {
    const spaceLabel = t(space.labelKey);
    const description = t(space.descriptionKey);
    if (space.entries.length === 1) {
      const entry = space.entries[0]!;
      const entryLabel = t(entry.labelKey);
      list.push({
        id: `destination:${space.id}`,
        href: entryHref(entry),
        section: entry.section,
        sub: entry.sub,
        label: spaceLabel,
        detail: entryLabel !== spaceLabel ? entryLabel : undefined,
        icon: space.icon,
        searchText: [spaceLabel, entryLabel, description].filter(Boolean).join(" "),
      });
    } else {
      for (const entry of space.entries) {
        const entryLabel = t(entry.labelKey);
        list.push({
          id: `destination:${entry.key}`,
          href: entryHref(entry),
          section: entry.section,
          sub: entry.sub,
          label: entryLabel,
          detail: spaceLabel,
          icon: entry.icon ?? space.icon,
          searchText: [entryLabel, spaceLabel].filter(Boolean).join(" "),
        });
      }
    }
  }
  for (const utility of UTILITY_DESTINATIONS) {
    const label = t(utility.labelKey);
    const description = t(utility.descriptionKey);
    list.push({
      id: `destination:${utility.id}`,
      href: destinationHref(utility.section),
      section: utility.section,
      label,
      icon: utility.icon,
      searchText: [label, description].filter(Boolean).join(" "),
    });
  }
  return list;
}

/** The entry a route shows. A sub-route opens its entry when one names it, else the section's plain entry. */
export function currentEntry(route: Route): SpaceEntry | undefined {
  const entries = SPACES.flatMap((space) => space.entries).filter((entry) => entry.section === route.section);
  const head = route.sub.split("/")[0];
  return entries.find((entry) => entry.sub !== undefined && entry.sub === head) ?? entries.find((entry) => !entry.sub);
}

export function spaceOf(section: Section): Space | undefined {
  return SPACES.find((space) => space.entries.some((entry) => entry.section === section));
}

export function currentRoute(): Route {
  return parseRoute(window.location.hash);
}
