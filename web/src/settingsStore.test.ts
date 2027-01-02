// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  buildAgentContextPreview,
  DEFAULT_PERSONAL_SETTINGS,
  DEFAULT_PROJECT_SETTINGS,
  readPersonalSettings,
  readProjectSettings,
  writePersonalSettings,
  writeProjectSettings,
} from "./settingsStore";

describe("settingsStore", () => {
  beforeEach(() => {
    const store = new Map<string, string>();
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
      removeItem: (k: string) => void store.delete(k),
      clear: () => void store.clear(),
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("isolates project settings per workspace and sanitizes claim prefixes", () => {
    writeProjectSettings("ws-alpha", {
      ...DEFAULT_PROJECT_SETTINGS,
      description: "Alpha topology project",
      claimPrefix: "top-123456",
      sharedAgentContext: "Use compact Hausdorff conventions.",
    });
    writeProjectSettings("ws-beta", {
      ...DEFAULT_PROJECT_SETTINGS,
      description: "Beta probability project",
      claimPrefix: "prb",
    });

    const alpha = readProjectSettings("ws-alpha").value;
    const beta = readProjectSettings("ws-beta").value;
    expect(alpha.claimPrefix).toBe("TOP12345");
    expect(alpha.sharedAgentContext).toContain("Hausdorff");
    expect(beta.claimPrefix).toBe("PRB");
    expect(beta.sharedAgentContext).toBe("");
  });

  it("builds explicit Agent context preview and respects opt-out flags", () => {
    const personal = {
      ...DEFAULT_PERSONAL_SETTINGS,
      researcherName: "Ada",
      aboutYou: "Prefer constructive proofs where possible.",
      includePersonalContext: true,
    };
    const project = {
      ...DEFAULT_PROJECT_SETTINGS,
      description: "Spectral graph theory",
      claimPrefix: "SGT",
      sharedAgentContext: "All graphs are finite and simple.",
      includeProjectContext: true,
    };
    writePersonalSettings(personal);
    expect(readPersonalSettings().value.researcherName).toBe("Ada");

    const full = buildAgentContextPreview(personal, project);
    expect(full.hasDisclosure).toBe(true);
    expect(full.sections).toHaveLength(2);
    expect(full.payloadText).toContain("Ada");
    expect(full.payloadText).toContain("constructive proofs");
    expect(full.payloadText).toContain("Claim prefix: SGT");
    expect(full.payloadText).toContain("finite and simple");

    const excluded = buildAgentContextPreview(
      { ...personal, includePersonalContext: false },
      { ...project, includeProjectContext: false },
    );
    expect(excluded.hasDisclosure).toBe(false);
    expect(excluded.payloadText).toBe("");
  });
});
