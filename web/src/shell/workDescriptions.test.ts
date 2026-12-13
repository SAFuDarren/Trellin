import { describe, expect, it } from "vitest";
import i18n from "i18next";
import { loadLanguageResource } from "../i18n";
import type { AgentWorkSummary } from "../api/agentWork";
import type { Job } from "../api/sections";
import type { TeamAgent } from "../api/teamAgents";
import { describeAgentTask, describeJob } from "./workDescriptions";

describe("shared job and Agent task descriptions (#282)", () => {
  it("describes a running proof job by kind, obligation, actor, and live elapsed time", () => {
    const t = i18n.getFixedT("en");
    const startedAt = "2026-11-20T11:57:55Z";
    const now = Date.parse("2026-11-20T12:00:00Z");
    const job: Job = {
      id: "j1",
      kind: "prove",
      state: "running",
      claim_id: "c1",
      claim_title: "Symmetry of addition",
      node_id: "obligation:55555555-5555-4555-8555-555555555555:2",
      provider: "codex-cli",
      model: "gpt-5-codex",
      model_job: true,
      target: null,
      enqueued_at: startedAt,
      submitted_at: null,
      running_since: startedAt,
      execution_ms: null,
      failure_code: null,
    };

    const described = describeJob(t, job, { now });
    expect(described.what).toBe("Proof job · Proof obligation 2");
    expect(described.what).not.toContain("GPT-5 Codex");
    expect(described.actor).toBe("Codex · GPT-5 Codex");
    expect(described.stateLabel).toBe("Running");
    expect(described.durationMs).toBe(125_000);
    expect(described.durationLabel).toBe("2 min 5 s");
    expect(described.durationLabel).not.toBe("Not recorded");
  });

  it("keeps unknown job codes out of the translated label and retains the recorded state", async () => {
    await loadLanguageResource("zh-CN");
    const job: Job = {
      id: "j3",
      kind: "solver_job_v3",
      state: "invalid_future_state",
      target: "experimental_target",
      claim_id: "c1",
      claim_title: "Symmetry of addition",
      node_id: null,
      provider: null,
      model: null,
      model_job: false,
      enqueued_at: "2026-11-20T11:50:00Z",
      submitted_at: null,
      running_since: null,
      execution_ms: null,
      failure_code: null,
    };
    for (const language of ["en", "zh-CN"]) {
      const t = i18n.getFixedT(language);
      const described = describeJob(t, job);
      expect(described.what).toBe(t("activityKind.task"));
      expect(described.stateLabel).toBe(language === "en" ? "Status unavailable" : "状态暂不可用");
      expect(described.state).toBe(job.state);
      expect(describeJob(t, { ...job, state: "budget_exhausted" }).stateLabel).toBe(
        t("activityState.budget_exhausted"),
      );
    }
  });

  it("describes a completed Lean check with its recorded duration and verifier actor", () => {
    const t = i18n.getFixedT("en");
    const job: Job = {
      id: "j2",
      kind: "verify",
      state: "succeeded",
      claim_id: "c1",
      claim_title: "Symmetry of addition",
      node_id: null,
      provider: null,
      model: null,
      model_job: false,
      target: "goal",
      enqueued_at: "2026-11-20T11:50:00Z",
      submitted_at: "2026-11-20T11:50:04Z",
      running_since: null,
      execution_ms: 4200,
      failure_code: null,
    };

    const described = describeJob(t, job);
    expect(described.what).toContain("Lean");
    expect(described.actor).toBe("Lean verifier");
    expect(described.durationMs).toBe(4200);
    expect(described.durationLabel).toBe("4 s");
  });

  it("describes an Agent task with resolved Agent name, mode, state, and elapsed time", () => {
    const t = i18n.getFixedT("en");
    const agent: TeamAgent = {
      id: "agent-1",
      revision: 1,
      connection_id: "conn-1",
      name: "Formal Reviewer",
      description: "Checks proofs",
      avatar: "compass",
      instructions: "",
      starters: [],
    };
    const task: AgentWorkSummary = {
      id: "t1",
      title: "Review lemma proof",
      agent_id: agent.id,
      agent_name: "Fallback name",
      mode: "review",
      status: "running",
      created_at: "2026-11-20T11:59:30Z",
      updated_at: "2026-11-20T11:59:30Z",
      delivery_sha256: null,
      predecessor_id: null,
      error: null,
    };

    const described = describeAgentTask(t, task, {
      agents: new Map([[agent.id, agent]]),
      now: Date.parse("2026-11-20T12:00:00Z"),
    });
    expect(described.what).toBe("Review lemma proof");
    expect(described.actor).toBe("Formal Reviewer");
    expect(described.stateLabel).toBe("Running");
    expect(described.durationLabel).toBe("30 s");
  });
});
