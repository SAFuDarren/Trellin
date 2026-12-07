import { describe, expect, it } from "vitest";
import type { ProjectClaim } from "../api/projectCanvas";
import type { InboxItem, Job } from "../api/sections";
import { buildClaimProgress } from "./claimProgress";

function claim(id: string, status = "open", obligations?: ProjectClaim["obligations"]): ProjectClaim {
  return { id, title: id, domain: "lean-core", status, obligations };
}

function inbox(claim_id: string | null, kind: string, detail: InboxItem["detail"] = null): InboxItem {
  return { claim_id, kind, detail, item_id: kind, claim_title: null, question: "", waiting_since: "", priority: 1 };
}

function job(claim_id: string | null, kind: string, state: string, model_job = false): Job {
  return {
    claim_id,
    kind,
    state,
    model_job,
    id: kind,
    claim_title: null,
    provider: null,
    model: null,
    target: null,
    node_id: null,
    enqueued_at: "",
    submitted_at: null,
    running_since: null,
    execution_ms: null,
    failure_code: null,
  };
}

describe("claim progress", () => {
  it("uses exact project counts and distinguishes zero from unknown", () => {
    const progress = buildClaimProgress({
      claims: [
        claim("math", "open", { verified: 3, total: 6 }),
        claim("empty", "open", { verified: 0, total: 0 }),
        claim("missing"),
      ],
    });
    expect(progress.get("math")).toEqual({ obligations: { verified: 3, total: 6 } });
    expect(progress.get("empty")).toEqual({ obligations: { verified: 0, total: 0 } });
    expect(progress.has("missing")).toBe(false);
  });

  it("uses actionable review and decision records, ignoring unassigned items", () => {
    const progress = buildClaimProgress({
      claims: [claim("history"), claim("interpretation", "awaiting_interpretation_review")],
      inbox: [
        inbox("evidence", "review_evidence", { kind: "counterexample" }),
        inbox("scope", "confirm_lean_statement"),
        inbox("changed-scope", "review_lean_scope_change"),
        inbox("premise", "decide_condition"),
        inbox("unknown", "other_review"),
        inbox(null, "checker_hold"),
        inbox(null, "clarify_formalization"),
        inbox(null, "confirm_intake"),
      ],
    });
    expect([...progress]).toEqual([
      ["interpretation", { state: "decision" }],
      ["evidence", { state: "review" }],
      ["scope", { state: "review" }],
      ["changed-scope", { state: "review" }],
      ["premise", { state: "decision" }],
    ]);
  });

  it("prioritizes action and recheck over active work and only names recorded proof work", () => {
    const progress = buildClaimProgress({
      claims: [claim("decision", "needs_recheck"), claim("recheck", "needs_recheck")],
      inbox: [inbox("decision", "choose_conjecture"), inbox("review", "confirm_formalization")],
      jobs: [
        job("decision", "verify", "running"),
        job("review", "prove", "running", true),
        job("recheck", "verify", "running"),
        job("check", "verify", "running"),
        job("model", "prove", "running", true),
        job("queue", "verify", "queued"),
        job("expired", "verify", "lease_expired"),
        job("other", "unrelated", "running"),
        job(null, "verify", "running"),
      ],
    });
    expect([...progress]).toEqual([
      ["decision", { state: "decision" }],
      ["recheck", { state: "recheck" }],
      ["review", { state: "review" }],
      ["check", { state: "verifying" }],
      ["model", { state: "running" }],
      ["queue", { state: "queued" }],
    ]);
  });

  it("reports exact readiness, running and decision gates only from current proof task responses", () => {
    const state = (proofTask: NonNullable<Parameters<typeof buildClaimProgress>[0]["proofTask"]>) =>
      buildClaimProgress({ proofTask }).get(proofTask.claim_id)?.state;
    expect(state({ claim_id: "c", state: "ready", can_start: true })).toBe("ready");
    expect(state({ claim_id: "c", state: "authorized", can_start: true })).toBe("ready");
    expect(state({ claim_id: "c", state: "running" })).toBe("running");
    expect(state({ claim_id: "c", state: "blocked", blocker: "proof_task.decision_needed" })).toBe("decision");
    expect(state({ claim_id: "c", state: "ready", can_start: false })).toBeUndefined();
    expect(state({ claim_id: "c", state: "authorized" })).toBeUndefined();
    expect(state({ claim_id: "c", state: "blocked", blocker: "proof_task.lean_unconfirmed" })).toBeUndefined();
    expect(state({ claim_id: "c", state: "stopped", can_start: true })).toBeUndefined();
  });

  it("links each claim to the visible claims it uses and that use it, and says which open claims can advance", () => {
    const related = (id: string, status: string, uses: string[]): ProjectClaim => ({ ...claim(id, status), uses });
    const progress = buildClaimProgress({
      claims: [
        { ...related("base", "proved", []), assurance: { kind: "lean", review: "approved", supporting: [] } },
        related("middle", "open", ["base"]),
        related("top", "open", ["base", "middle", "withdrawn", "top"]),
        related("alone", "open", []),
        related("done", "proved", ["middle"]),
        claim("legacy"),
      ],
    });
    expect(progress.get("base")).toEqual({
      assurance: { kind: "lean", review: "approved", supporting: [] },
      usedBy: ["middle", "top"],
    });
    expect(progress.get("middle")).toEqual({ uses: ["base"], usedBy: ["top", "done"], canAdvance: true });
    // Claims off the map and the claim itself are not dependencies.
    expect(progress.get("top")).toEqual({ uses: ["base", "middle"], canAdvance: false });
    expect(progress.get("alone")).toEqual({ canAdvance: true });
    expect(progress.get("done")).toEqual({ uses: ["middle"] });
    // A server without the relation fields leaves the claim unclassified.
    expect(progress.has("legacy")).toBe(false);
  });

  it("attaches live named-Agent Squad runs onto the claim they work on", () => {
    const progress = buildClaimProgress({
      claims: [claim("target", "open")],
      offers: [
        {
          id: "offer-1",
          created_at: "2026-12-07T00:00:00Z",
          input_status: "ready",
          inputs: [],
          direction: {
            title: "Check boundary case",
            question: "Does it hold at the boundary?",
            deliverable: "Short note",
            acceptance_criteria: "Checked",
            required_capabilities: [],
            claim_id: "target",
            proof_note: null,
          },
        },
      ],
      runs: [
        {
          id: "run-1",
          offer_id: "offer-1",
          workspace_id: "ws-1",
          stage: "review",
          state: "running",
          outcome: null,
          created_at: "2026-12-07T00:00:00Z",
          updated_at: "2026-12-07T00:00:00Z",
          steps: [],
          report: null,
          reconciliation: null,
          progress: { archived: false, blocker: null, responsible_agent_id: "rev-agent" },
          plan: {
            id: "plan-1",
            workspace_id: "ws-1",
            squad: {
              id: "sq",
              revision: 1,
              name: "Squad",
              template_id: "execute-and-review",
              template_version: 1,
              executor_id: "exec-agent",
              reviewer_id: "rev-agent",
            },
            template: { id: "execute-and-review", version: 1, max_rework: 1, stages: [] },
            offer: { id: "offer-1", fingerprint: "a".repeat(64), inputs: [] },
          },
          scopes: {
            executor: {
              agent_id: "exec-agent",
              agent_name: "Methods Agent",
              agent_revision: 1,
              title: "Check boundary case",
              external: false,
              tools: [],
              connection: { id: "c1", provider: "ollama-native", model: "local", fingerprint: "a".repeat(64) },
              limits: { wall_seconds: 60, max_output_tokens: 1000, output_token_limit_enforced: true },
            },
            reviewer: {
              agent_id: "rev-agent",
              agent_name: "Review Agent",
              agent_revision: 1,
              title: "Check boundary case",
              external: false,
              tools: [],
              connection: { id: "c2", provider: "ollama-native", model: "local", fingerprint: "b".repeat(64) },
              limits: { wall_seconds: 60, max_output_tokens: 1000, output_token_limit_enforced: true },
            },
          },
        },
      ],
    });
    expect(progress.get("target")?.state).toBe("running");
    expect(progress.get("target")?.activeAgents).toEqual([
      {
        agentName: "Review Agent",
        role: "reviewer",
        stage: "review",
        state: "running",
        runId: "run-1",
        offerId: "offer-1",
        issueTitle: "Check boundary case",
      },
    ]);
  });
});
