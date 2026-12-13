// SPDX-License-Identifier: Apache-2.0
/// <reference types="vite/client" />
import { describe, expect, it } from "vitest";
import type { AgentWorkStatus } from "../api/agentWork";
import en from "../i18n/en.json";
import zh from "../i18n/zh-CN.json";
import { nodeStatusValue } from "../workbench/text";
import { BOARD_STATUSES } from "../workbench/claimBoard";
import { statusSpec, type ClaimStatus, type Glyph, type Tone } from "./status";

// Adding a new domain state requires an explicit choice of both shape and tone.
const claims = {
  open: ["circle", "open"],
  proved: ["check", "ok"],
  available: ["book", "ok"],
  refuted: ["cross", "bad"],
  needs_recheck: ["refresh", "bad"],
  awaiting_interpretation_review: ["question", "review"],
  draft: ["dashed", "planned"],
  archived: ["record", ""],
  superseded: ["record", ""],
} as const satisfies Record<ClaimStatus, [Glyph, Tone]>;
const tasks = {
  queued: ["clock", "planned"],
  running: ["running", "live"],
  blocked: ["blocked", "bad"],
  delivered: ["review", "review"],
  deliveryRecorded: ["record", ""],
  accepted: ["check", "ok"],
  failed: ["cross", "bad"],
  returned: ["return", "bad"],
  interrupted: ["blocked", "bad"],
} as const satisfies Record<AgentWorkStatus | "deliveryRecorded", [Glyph, Tone]>;

describe("shared status vocabulary", () => {
  for (const [kind, matrix] of [
    ["claim", claims],
    ["task", tasks],
  ] as const) {
    it("defines a glyph, semantic tone and both translations for each " + kind, () => {
      if (kind === "claim") expect(Object.keys(matrix)).toEqual(expect.arrayContaining([...BOARD_STATUSES]));
      else expect(Object.keys(matrix).sort()).toEqual(Object.keys(en.agentWork.status).sort());
      for (const [value, [glyph, tone]] of Object.entries(matrix)) {
        const spec = statusSpec(kind, value);
        expect(spec).toEqual({ glyph, tone, key: (kind === "claim" ? "status." : "agentWork.status.") + value });
        for (const catalog of [en, zh]) {
          const labels: Record<string, string> = kind === "claim" ? catalog.status : catalog.agentWork.status;
          expect(labels[value]).toMatch(/\S/);
        }
      }
    });
  }
  it("distinguishes a pending human choice, a recheck, and an enabled rule from running work", () => {
    for (const catalog of [en, zh]) {
      expect(catalog.claimProgress.states.recheck).toEqual(catalog.status.needs_recheck);
    }
    expect(statusSpec("progress", "decision").glyph).not.toEqual(statusSpec("claim", "needs_recheck").glyph);
    expect(statusSpec("automation", "active").glyph).not.toEqual(statusSpec("task", "running").glyph);
    for (const kind of ["activity", "job", "node", "progress"] as const) {
      expect(statusSpec(kind, "running")).toMatchObject({ tone: "live", glyph: "running" });
      expect(statusSpec(kind, "queued")).toMatchObject({ tone: "planned", glyph: "clock" });
    }
    expect(statusSpec("claim", "new_backend_state")).toEqual({
      tone: "",
      glyph: "minus",
      key: "activityCopy.unknownState",
    });
  });
  it("distinguishes confirmed inputs, rechecks and withdrawals by shape", () => {
    for (const kind of ["hypothesis", "library"]) {
      for (const [status, expected] of [
        ["approved", kind === "library" ? "book" : "square"],
        [kind === "library" ? "available" : "confirmed", kind === "library" ? "book" : "square"],
        ["needs_recheck", "refresh"],
        ["withdrawn", "stop"],
      ] as const) {
        const node = { id: "input", kind, status };
        expect(statusSpec("node", nodeStatusValue(node, false)).glyph).toBe(expected);
        expect(statusSpec("node", nodeStatusValue(node, true)).glyph).toBe("blocked");
      }
    }
  });
  it("keeps status palettes out of views and status glyph colours out of their styles", () => {
    const sources = import.meta.glob<string>(
      [
        "../components/**/*.tsx",
        "../pages/**/*.tsx",
        "../styles/**/*.css",
        "../components/**/*.css",
        "../shell/**/*.css",
        "!**/*.test.tsx",
      ],
      { eager: true, query: "?raw", import: "default" },
    );
    expect(Object.keys(sources).length).toBeGreaterThan(0);
    for (const [file, src] of Object.entries(sources)) {
      if (file.endsWith(".css")) {
        expect(src, file).not.toMatch(/\.(?:status-dot|lanes-dot)\b/);
        expect(src, file).not.toMatch(
          /(?:\.status-mark|\.waiting-mark)[^{]*\{[^}]*(?:color|background|stroke|fill)\s*:\s*(?:var\(|#|rgb|hsl|color-mix)/,
        );
      } else {
        expect(src, file).not.toMatch(
          /className="(?:status-dot|lanes-dot|mark)"|\bconst\s+(?:\w*_)?(?:tones|statusColors|statusTones)\s*[:=]/i,
        );
      }
    }
  });
});
