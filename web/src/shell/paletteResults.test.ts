import { describe, expect, it } from "vitest";
import i18n from "i18next";
import "../i18n";
import type { AgentWorkSummary } from "../api/agentWork";
import type { InboxItem } from "../api/sections";
import type { TeamAgent } from "../api/teamAgents";
import { buildAgentTaskPaletteEntries, buildReviewPaletteEntries } from "./paletteResults";

const TASK_ID = "11111111-2222-4333-8444-555555555555";
const REVIEW_ID = "77777777-7777-4777-8777-777777777777";
const GOAL_ID = "88888888-8888-4888-8888-888888888888";
const RUN_ID = "99999999-9999-4999-8999-999999999999";

describe("command palette Work tasks and review entries (#299)", () => {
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
    id: TASK_ID,
    title: "Verify induction base case",
    agent_id: agent.id,
    agent_name: "Fallback Reviewer",
    mode: "review",
    status: "delivered",
    created_at: "2026-11-20T11:00:00Z",
    updated_at: "2026-11-20T11:05:00Z",
    delivery_sha256: "a".repeat(64),
    predecessor_id: null,
    error: null,
  };
  const reviewItem: InboxItem = {
    kind: "review_evidence",
    item_id: REVIEW_ID,
    claim_id: "c1",
    claim_title: "Symmetry of addition",
    waiting_since: "2026-11-20T11:00:00Z",
    question: "Approve reverseZeroAdd?",
    detail: { declaration: "Research.reverseZeroAdd", title: "reverseZeroAdd" },
    priority: 1,
  };

  it("formats Agent tasks with owner, state, canonical route, and exact-ID-only search matching", () => {
    const partial = buildAgentTaskPaletteEntries({
      tasks: [task],
      agents: new Map([[agent.id, agent]]),
      queryText: "11111111",
      t,
    });
    expect(partial[0]).toMatchObject({
      id: `task:${TASK_ID}`,
      label: "Verify induction base case",
      detail: "Formal Reviewer · Awaiting review",
      section: "agent-work",
      sub: TASK_ID,
    });
    expect(partial[0]?.searchText ?? "").not.toContain(TASK_ID);

    const exact = buildAgentTaskPaletteEntries({
      tasks: [task],
      agents: new Map([[agent.id, agent]]),
      queryText: TASK_ID.toUpperCase(),
      t,
    });
    expect(exact[0]?.searchText).toContain(TASK_ID);
  });

  it("formats review items by declaration, claim, exact ID, and canonical routes across kinds", () => {
    const goalItem: InboxItem = {
      kind: "choose_conjecture",
      item_id: GOAL_ID,
      claim_id: null,
      claim_title: "Select next conjecture",
      waiting_since: "2026-11-20T11:00:00Z",
      question: "",
      detail: null,
      priority: 1,
    };
    const squadRunItem: InboxItem = {
      kind: "review_squad_run",
      item_id: RUN_ID,
      claim_id: "c1",
      claim_title: "Symmetry of addition",
      waiting_since: "2026-11-20T11:00:00Z",
      question: "",
      detail: null,
      priority: 1,
    };

    const byDeclaration = buildReviewPaletteEntries({
      items: [reviewItem, goalItem, squadRunItem],
      queryText: "reverseZeroAdd",
      t,
    });
    expect(byDeclaration[0]).toMatchObject({
      id: `review:review_evidence:${REVIEW_ID}`,
      label: "reverseZeroAdd",
      detail: "Symmetry of addition · Verified result to review",
      section: "review",
      sub: REVIEW_ID,
    });
    expect(byDeclaration[0]?.searchText).toContain("Research.reverseZeroAdd");
    expect(byDeclaration[0]?.searchText).not.toContain(REVIEW_ID);
    expect(byDeclaration[1]).toMatchObject({ section: "review", sub: `goal:${GOAL_ID}` });
    expect(byDeclaration[2]).toMatchObject({ section: "agent-work", sub: `research-issues/run/${RUN_ID}` });

    const byExactId = buildReviewPaletteEntries({
      items: [reviewItem],
      queryText: REVIEW_ID,
      t,
    });
    expect(byExactId[0]?.searchText).toContain(REVIEW_ID);
  });
});
