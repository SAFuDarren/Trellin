import { useEffect, useState } from "react";

export const ITEM_OPEN_MODES = ["side_preview", "full_page"] as const;
export type ItemOpenMode = (typeof ITEM_OPEN_MODES)[number];

export const NOTIFICATION_MODES = ["all", "waiting_only", "muted"] as const;
export type NotificationMode = (typeof NOTIFICATION_MODES)[number];

export const DEFAULT_CLAIM_VIEWS = ["by_domain", "board", "list", "table"] as const;
export type DefaultClaimView = (typeof DEFAULT_CLAIM_VIEWS)[number];

export type PersonalSettings = {
  timeZone: string;
  itemOpenMode: ItemOpenMode;
  notificationMode: NotificationMode;
  researcherName: string;
  aboutYou: string;
  includePersonalContext: boolean;
};

export type ProjectSettings = {
  description: string;
  claimPrefix: string;
  sharedAgentContext: string;
  includeProjectContext: boolean;
  defaultClaimView: DefaultClaimView;
  domainsList: string;
  reviewDefaultReason: string;
};

export const DEFAULT_PERSONAL_SETTINGS: PersonalSettings = {
  timeZone: "",
  itemOpenMode: "side_preview",
  notificationMode: "all",
  researcherName: "",
  aboutYou: "",
  includePersonalContext: true,
};

export const DEFAULT_PROJECT_SETTINGS: ProjectSettings = {
  description: "",
  claimPrefix: "CLM",
  sharedAgentContext: "",
  includeProjectContext: true,
  defaultClaimView: "by_domain",
  domainsList: "",
  reviewDefaultReason: "",
};

const PERSONAL_KEY = "trellin.personalSettings";
const PROJECT_KEY_PREFIX = "trellin.projectSettings:";
const PROJECT_SCOPE_FALLBACK = "default";

function sanitizeClaimPrefix(value: string): string {
  const cleaned = value
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .slice(0, 8);
  return cleaned || "CLM";
}

function projectStorageKey(workspace?: string): string {
  const scope = workspace?.trim() || PROJECT_SCOPE_FALLBACK;
  return `${PROJECT_KEY_PREFIX}${scope}`;
}

export function readPersonalSettings(): { value: PersonalSettings; unsaved: boolean } {
  try {
    const raw = window.localStorage.getItem(PERSONAL_KEY);
    if (!raw) return { value: { ...DEFAULT_PERSONAL_SETTINGS }, unsaved: false };
    const parsed = JSON.parse(raw) as Partial<PersonalSettings>;
    return {
      value: {
        timeZone: typeof parsed.timeZone === "string" ? parsed.timeZone.slice(0, 80) : "",
        itemOpenMode: parsed.itemOpenMode === "full_page" ? "full_page" : "side_preview",
        notificationMode:
          parsed.notificationMode === "waiting_only" || parsed.notificationMode === "muted"
            ? parsed.notificationMode
            : "all",
        researcherName: typeof parsed.researcherName === "string" ? parsed.researcherName.slice(0, 80) : "",
        aboutYou: typeof parsed.aboutYou === "string" ? parsed.aboutYou.slice(0, 1200) : "",
        includePersonalContext: parsed.includePersonalContext !== false,
      },
      unsaved: false,
    };
  } catch {
    return { value: { ...DEFAULT_PERSONAL_SETTINGS }, unsaved: true };
  }
}

export function writePersonalSettings(next: PersonalSettings): boolean {
  try {
    window.localStorage.setItem(PERSONAL_KEY, JSON.stringify(next));
    return true;
  } catch {
    return false;
  }
}

export function readProjectSettings(workspace?: string): { value: ProjectSettings; unsaved: boolean } {
  try {
    const raw = window.localStorage.getItem(projectStorageKey(workspace));
    if (!raw) return { value: { ...DEFAULT_PROJECT_SETTINGS }, unsaved: false };
    const parsed = JSON.parse(raw) as Partial<ProjectSettings>;
    return {
      value: {
        description: typeof parsed.description === "string" ? parsed.description.slice(0, 400) : "",
        claimPrefix: typeof parsed.claimPrefix === "string" ? sanitizeClaimPrefix(parsed.claimPrefix) : "CLM",
        sharedAgentContext:
          typeof parsed.sharedAgentContext === "string" ? parsed.sharedAgentContext.slice(0, 2000) : "",
        includeProjectContext: parsed.includeProjectContext !== false,
        defaultClaimView:
          parsed.defaultClaimView === "board" ||
          parsed.defaultClaimView === "list" ||
          parsed.defaultClaimView === "table"
            ? parsed.defaultClaimView
            : "by_domain",
        domainsList: typeof parsed.domainsList === "string" ? parsed.domainsList.slice(0, 400) : "",
        reviewDefaultReason:
          typeof parsed.reviewDefaultReason === "string" ? parsed.reviewDefaultReason.slice(0, 300) : "",
      },
      unsaved: false,
    };
  } catch {
    return { value: { ...DEFAULT_PROJECT_SETTINGS }, unsaved: true };
  }
}

export function writeProjectSettings(workspace: string | undefined, next: ProjectSettings): boolean {
  try {
    const normalized: ProjectSettings = {
      ...next,
      claimPrefix: sanitizeClaimPrefix(next.claimPrefix),
    };
    window.localStorage.setItem(projectStorageKey(workspace), JSON.stringify(normalized));
    return true;
  } catch {
    return false;
  }
}

export type AgentContextPreviewSection = {
  scope: "personal" | "project";
  content: string;
};

export type AgentContextPreview = {
  hasDisclosure: boolean;
  sections: AgentContextPreviewSection[];
  payloadText: string;
};

export function buildAgentContextPreview(personal: PersonalSettings, project: ProjectSettings): AgentContextPreview {
  const sections: AgentContextPreviewSection[] = [];
  const personalLines: string[] = [];
  if (personal.includePersonalContext) {
    if (personal.researcherName.trim()) personalLines.push(`Researcher: ${personal.researcherName.trim()}`);
    if (personal.aboutYou.trim()) personalLines.push(personal.aboutYou.trim());
  }
  if (personalLines.length > 0) {
    sections.push({ scope: "personal", content: personalLines.join("\n") });
  }

  const projectLines: string[] = [];
  if (project.includeProjectContext) {
    if (project.description.trim()) projectLines.push(`Project description: ${project.description.trim()}`);
    if (project.claimPrefix.trim() && project.claimPrefix.trim() !== "CLM") {
      projectLines.push(`Claim prefix: ${sanitizeClaimPrefix(project.claimPrefix)}`);
    }
    if (project.sharedAgentContext.trim()) projectLines.push(project.sharedAgentContext.trim());
  }
  if (projectLines.length > 0) {
    sections.push({ scope: "project", content: projectLines.join("\n") });
  }

  const payloadText = sections
    .map((section) => `[${section.scope === "personal" ? "Personal context" : "Project context"}]\n${section.content}`)
    .join("\n\n");

  return {
    hasDisclosure: sections.length > 0,
    sections,
    payloadText,
  };
}

export function usePersonalSettings() {
  const [state, setState] = useState(() => readPersonalSettings());

  useEffect(() => {
    function onStorage(event: StorageEvent) {
      if (event.key === PERSONAL_KEY || event.key === null) setState(readPersonalSettings());
    }
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  const update = (patch: Partial<PersonalSettings>) => {
    setState((prev) => {
      const next = { ...prev.value, ...patch };
      const saved = writePersonalSettings(next);
      return { value: next, unsaved: !saved };
    });
  };

  return { ...state, update };
}

export function useProjectSettings(workspace?: string) {
  const [state, setState] = useState(() => readProjectSettings(workspace));

  useEffect(() => {
    setState(readProjectSettings(workspace));
    const targetKey = projectStorageKey(workspace);
    function onStorage(event: StorageEvent) {
      if (event.key === targetKey || event.key === null) setState(readProjectSettings(workspace));
    }
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, [workspace]);

  const update = (patch: Partial<ProjectSettings>) => {
    setState((prev) => {
      const next: ProjectSettings = {
        ...prev.value,
        ...patch,
      };
      const saved = writeProjectSettings(workspace, next);
      return { value: next, unsaved: !saved };
    });
  };

  return { ...state, update };
}
