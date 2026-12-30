// SPDX-License-Identifier: Apache-2.0
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../i18n";
import i18n from "../i18n";
import type { ResearchMethodsReview } from "../api/researchMethods";
import { ResearchMethodsView } from "./ResearchMethodsView";

const WORKSPACE = "11111111-1111-4111-8111-111111111111";

const FIXTURE: ResearchMethodsReview = {
  workspace_id: WORKSPACE,
  period: "90d",
  included_sources: ["conversation", "note", "decision", "artifact"],
  scanned_counts: { conversation: 3, note: 1, decision: 1, artifact: 0 },
  removed_count: 0,
  summaries: [
    {
      technique: "counterexample_search",
      status: "observed_strength",
      total_examples: 2,
      applied_count: 1,
      evaluated_count: 1,
      suggested_only_count: 0,
      ambiguous_count: 0,
      distinct_contexts: 2,
      recent_uses: 2,
      last_used_at: "2026-12-29T08:00:00Z",
      example_ids: ["ex-1", "ex-2"],
    },
    {
      technique: "matched_comparison",
      status: "suggested_only",
      total_examples: 1,
      applied_count: 0,
      evaluated_count: 0,
      suggested_only_count: 1,
      ambiguous_count: 0,
      distinct_contexts: 1,
      recent_uses: 0,
      last_used_at: "2026-12-27T10:01:00Z",
      example_ids: ["ex-ai"],
    },
    {
      technique: "boundary_analysis",
      status: "insufficient_evidence",
      total_examples: 1,
      applied_count: 0,
      evaluated_count: 0,
      suggested_only_count: 0,
      ambiguous_count: 1,
      distinct_contexts: 1,
      recent_uses: 0,
      last_used_at: "2026-12-28T10:01:00Z",
      example_ids: ["ex-amb"],
    },
  ],
  strengths: [
    {
      technique: "counterexample_search",
      applied_or_evaluated_count: 2,
      distinct_contexts: 2,
      recent_uses: 2,
      example_ids: ["ex-1", "ex-2"],
    },
  ],
  examples: [
    {
      id: "ex-1",
      revision: 0,
      technique: "counterexample_search",
      engagement: "applied",
      occurred_at: "2026-12-29T08:00:00Z",
      context_id: "claim-1",
      context_label: "Main convergence lemma",
      claim_id: "claim-1",
      source_kind: "conversation",
      source_id: "thread-1",
      source_href: "#chat/thread-1",
      source_excerpt: "I constructed a small counterexample on n=3 and found the unnormalized claim fails.",
      summary: "Constructed a counterexample on n=3 showing the unnormalized claim fails.",
      researcher_contribution: "Constructed the n=3 counterexample.",
      ai_contribution: "Suggested narrowing the domain to normalized kernels.",
      outcome: "Narrowed the claim to normalized kernels.",
      outcome_supported: true,
      researcher_note: "",
      corrected: false,
      removed: false,
    },
    {
      id: "ex-ai",
      revision: 0,
      technique: "matched_comparison",
      engagement: "suggested_only",
      occurred_at: "2026-12-27T10:01:00Z",
      context_id: "claim-1",
      context_label: "Main convergence lemma",
      claim_id: "claim-1",
      source_kind: "conversation",
      source_id: "thread-1",
      source_href: "#chat/thread-1",
      source_excerpt: "You could run a matched comparison against the standard baseline under the same budget.",
      summary: "AI suggested a matched comparison against the standard baseline.",
      researcher_contribution: "",
      ai_contribution: "Proposed running a matched comparison under the same budget.",
      outcome: "",
      outcome_supported: false,
      researcher_note: "",
      corrected: false,
      removed: false,
    },
    {
      id: "ex-amb",
      revision: 0,
      technique: "boundary_analysis",
      engagement: "ambiguous",
      occurred_at: "2026-12-28T10:01:00Z",
      context_id: "thread:thread-2",
      context_label: "Early sketch notes",
      claim_id: null,
      source_kind: "conversation",
      source_id: "thread-2",
      source_href: "#chat/thread-2",
      source_excerpt: "Maybe there are some boundary cases here later, not sure yet.",
      summary: "Tentative mention of boundary cases without concrete evaluation.",
      researcher_contribution: "Briefly wondered about boundary cases.",
      ai_contribution: "",
      outcome: "",
      outcome_supported: false,
      researcher_note: "",
      corrected: false,
      removed: false,
    },
  ],
  evidence_limits: [
    { code: "ai_only_suggestions", excluded_sources: [], count: 1 },
    { code: "ambiguous_examples", excluded_sources: [], count: 1 },
    { code: "privacy_boundary", excluded_sources: [], count: 0 },
  ],
  practice_opportunities: [
    {
      technique: "matched_comparison",
      basis: "ai_suggested_untested",
      target_label: "Main convergence lemma",
      target_href: "#chat/thread-1",
      supporting_example_ids: ["ex-ai"],
    },
  ],
  privacy_notice: "local_only_requires_approval",
};

afterEach(async () => {
  cleanup();
  vi.unstubAllGlobals();
  await i18n.changeLanguage("en");
});

describe("ResearchMethodsView", () => {
  it("renders strengths, AI-only suggestions, ambiguous examples, source links, and supports correction, removal, and scope narrowing", async () => {
    let state = structuredClone(FIXTURE);
    const fetchMock = vi.fn(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/research-methods/scope") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        state = { ...state, period: body.period, included_sources: body.included_sources };
        return Response.json({ workspace_id: WORKSPACE, ...body, updated_at: "2026-12-30T12:00:00Z" });
      }
      if (path.startsWith("/api/research-methods/override") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        state = {
          ...state,
          examples: state.examples.map((ex) =>
            ex.id === body.example_id
              ? {
                  ...ex,
                  revision: ex.revision + 1,
                  engagement: body.engagement,
                  summary: body.summary,
                  researcher_note: body.researcher_note,
                  corrected: true,
                }
              : ex,
          ),
        };
        return Response.json({ override: { example_id: body.example_id, revision: 1 } });
      }
      if (path.startsWith("/api/research-methods/remove") && init?.method === "POST") {
        const body = JSON.parse(String(init.body));
        state = {
          ...state,
          removed_count: body.removed ? 1 : 0,
          examples: state.examples.filter((ex) => ex.id !== body.example_id),
        };
        return Response.json({ override: { example_id: body.example_id, revision: 1, removed: body.removed } });
      }
      return Response.json(state);
    });
    vi.stubGlobal("fetch", fetchMock);

    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <ResearchMethodsView session="sess-1" workspace={WORKSPACE} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Observed strengths")).toBeTruthy();
    expect(screen.getAllByText("Searching for a counterexample").length).toBeGreaterThan(0);
    expect(screen.getByText("No researcher application recorded yet.")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Open source" })[0]!.getAttribute("href")).toBe("#chat/thread-1");

    // Correct the ambiguous example
    const correctButtons = screen.getAllByRole("button", { name: "Correct" });
    fireEvent.click(correctButtons[2]!);
    const noteInput = screen.getByLabelText("Researcher note");
    fireEvent.change(noteInput, { target: { value: "Checked n=0 explicitly after chat." } });
    fireEvent.click(screen.getByRole("button", { name: "Save correction" }));

    await waitFor(() => {
      expect(screen.getByText("Checked n=0 explicitly after chat.")).toBeTruthy();
    });

    // Narrow scope to 30d
    fireEvent.click(screen.getByRole("button", { name: "Last 30 days" }));
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/research-methods/scope",
        expect.objectContaining({ method: "POST" }),
      );
    });

    // Remove an entry
    const removeButtons = screen.getAllByRole("button", { name: "Remove" });
    fireEvent.click(removeButtons[0]!);
    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        "/api/research-methods/remove",
        expect.objectContaining({ method: "POST" }),
      );
    });
  });

  it("displays insufficient evidence honestly in Chinese when no records match", async () => {
    await i18n.changeLanguage("zh-CN");
    const emptyReview: ResearchMethodsReview = {
      ...FIXTURE,
      summaries: [],
      strengths: [],
      examples: [],
      practice_opportunities: [],
      evidence_limits: [
        { code: "no_records", excluded_sources: [], count: 0 },
        { code: "privacy_boundary", excluded_sources: [], count: 0 },
      ],
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json(emptyReview)),
    );

    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <ResearchMethodsView session="sess-zh" workspace={WORKSPACE} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("当前范围内暂无方法记录")).toBeTruthy();
    expect(screen.getByText("证据尚不足以归纳稳定优势。")).toBeTruthy();
  });
});
