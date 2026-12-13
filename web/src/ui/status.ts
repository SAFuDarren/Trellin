// SPDX-License-Identifier: Apache-2.0
import type { AgentWorkStatus } from "../api/agentWork";
import type { BOARD_STATUSES } from "../workbench/claimBoard";
import type { ClaimProgress } from "../workbench/claimProgress";

// The same wire value can mean different things. An active rule is enabled,
// while active research is in progress. Keep that distinction at the boundary.
export type Tone = "ok" | "review" | "bad" | "open" | "planned" | "" | "live";
export const PROOF_LEGEND_ORDER = ["ok", "review", "bad", "open", "planned"] as const;
const symbols = {
  open: ["open", "circle"],
  running: ["live", "running"],
  queued: ["planned", "clock"],
  waiting: ["planned", "dashed"],
  review: ["review", "review"],
  decision: ["review", "question"],
  recheck: ["bad", "refresh"],
  failed: ["bad", "cross"],
  blocked: ["bad", "blocked"],
  returned: ["bad", "return"],
  done: ["ok", "check"],
  reusable: ["ok", "book"],
  enabled: ["open", "switch"],
  paused: ["", "pause"],
  stopped: ["", "stop"],
  recorded: ["", "record"],
  input: ["", "square"],
  libraryInput: ["", "book"],
  unknown: ["", "minus"],
} as const satisfies Record<string, readonly [Tone, string]>;

type SymbolName = keyof typeof symbols;
export type Glyph = (typeof symbols)[SymbolName][1];
export type ClaimStatus = (typeof BOARD_STATUSES)[number] | "available" | "draft" | "archived" | "superseded";
const claims = {
  open: "open",
  proved: "done",
  refuted: "failed",
  awaiting_interpretation_review: "decision",
  needs_recheck: "recheck",
  available: "reusable",
  draft: "waiting",
  superseded: "recorded",
  archived: "recorded",
} as const satisfies Record<ClaimStatus, SymbolName>;
const tasks = {
  queued: "queued",
  running: "running",
  blocked: "blocked",
  delivered: "review",
  deliveryRecorded: "recorded",
  failed: "failed",
  interrupted: "blocked",
  accepted: "done",
  returned: "returned",
} as const satisfies Record<AgentWorkStatus | "deliveryRecorded", SymbolName>;
const progress = {
  review: "review",
  decision: "decision",
  verifying: "running",
  running: "running",
  recheck: "recheck",
  ready: "open",
  queued: "queued",
} as const satisfies Record<NonNullable<ClaimProgress["state"]>, SymbolName>;
const nodes = {
  ...claims,
  input: "input",
  library_input: "libraryInput",
  withdrawn: "stopped",
  verified: "done",
  proved_goal: "done",
  approved: "done",
  route_checked: "done",
  lemma_verified: "done",
  awaiting_review: "review",
  awaiting_statement_review: "review",
  blocked: "blocked",
  failed: "failed",
  rejected: "failed",
  returned: "returned",
  stale: "recheck",
  unsolved: "open",
  pending: "open",
  ready: "open",
  planned: "waiting",
  awaiting_obligations: "waiting",
  waiting_for_theorems: "waiting",
  waiting_for_reduction: "recheck",
  running: "running",
  queued: "queued",
} as const;
const domains = {
  claim: ["status", claims],
  progress: ["claimProgress.states", progress],
  task: ["agentWork.status", tasks],
  node: ["status", nodes],
  job: [
    "activityState",
    {
      running: "running",
      queued: "queued",
      leased: "running",
      waiting_retry: "queued",
      waiting_dependency: "waiting",
      lease_expired: "failed",
      failed: "failed",
      blocked: "blocked",
      cancelled: "stopped",
      stopped: "stopped",
      succeeded: "done",
      completed: "done",
      finished: "done",
      ready: "open",
      recorded: "recorded",
      lemma_verified: "done",
      route_checked: "done",
      awaiting_evidence_review: "review",
      budget_exhausted: "blocked",
      proof_search_blocked: "blocked",
      open: "open",
    },
  ],
  placement: [
    "workResults.placement",
    {
      attached: "done",
      candidate: "open",
      supporting: "input",
      historical: "recorded",
      unplaced: "waiting",
      untargeted: "waiting",
      unresolved: "decision",
      needs_recheck: "recheck",
      dismissed: "stopped",
    },
  ],
  check: ["checkStatus", { ok: "done", fail: "failed", warn: "review", skip: "waiting" }],
  activity: [
    "workspaceActivity.filter",
    {
      running: "running",
      queued: "queued",
      review: "review",
      attention: "decision",
      completed: "recorded",
    },
  ],
  waiting: [
    "workPanel.kinds",
    { review: "review", confirm: "review", question: "decision", failed: "failed", delivery: "review" },
  ],
  automation: ["progressPage.state", { active: "enabled", paused: "paused", proposed: "review", stopped: "stopped" }],
  issue: [
    "researchIssueBoard.status",
    {
      backlog: "waiting",
      todo: "open",
      active: "open",
      review: "review",
      blocked: "blocked",
      done: "done",
      unavailable: "unknown",
    },
  ],
  library: ["library", { withdrawn: "stopped", needsRecheck: "recheck", admitted: "done", notAdmitted: "waiting" }],
  foundation: ["projectCanvas.foundations", { current: "done", stale: "recheck", retired: "stopped" }],
  tone: [
    "tone",
    { ok: "done", review: "review", bad: "blocked", open: "open", planned: "waiting", "": "input", live: "running" },
  ],
} as const satisfies Record<string, readonly [string, Record<string, SymbolName>]>;
export type StatusKind = keyof typeof domains;

export function statusSpec(kind: StatusKind, value: string) {
  const [prefix, mapping]: readonly [string, Readonly<Record<string, SymbolName>>] = domains[kind];
  const symbol = Object.hasOwn(mapping, value) ? mapping[value]! : "unknown";
  const [tone, glyph] = symbols[symbol];
  let key = prefix + "." + value;
  if (symbol === "unknown") key = "activityCopy.unknownState";
  else if (kind === "foundation" && value === "stale") key = "library.needsRecheck";
  else if (kind === "node" && value === "input") key = "status.confirmed";
  else if (kind === "node" && value === "library_input") key = "status.available";
  else if (kind === "node" && value === "queued") key = "activityState.queued";
  else if (kind === "tone" && !value) key = "activityCopy.unknownState";
  else if (kind === "tone" && value === "live") key = "activityState.running";
  return { tone, glyph, key };
}
