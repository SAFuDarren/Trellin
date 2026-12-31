// SPDX-License-Identifier: Apache-2.0
import { expect, test } from "@playwright/test";

const WORKSPACE = "10000000-0000-4000-8000-000000000134";

function makeReview(overrides: Record<string, unknown> = {}) {
  return {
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
        source_excerpt: "Constructed a counterexample on n=3 showing the unnormalized bound fails.",
        summary: "Constructed a counterexample on n=3.",
        researcher_contribution: "Constructed the n=3 counterexample.",
        ai_contribution: "Summarized the narrowed domain.",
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
        source_excerpt: "AI proposed running a matched comparison under the same budget.",
        summary: "AI suggested a matched comparison.",
        researcher_contribution: "",
        ai_contribution: "Proposed matched comparison under the same budget.",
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
        source_excerpt: "Maybe boundary cases matter later, not sure yet.",
        summary: "Tentative mention of boundary cases.",
        researcher_contribution: "Mentioned boundary cases tentatively.",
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
    ...overrides,
  };
}

test("reviews research techniques, distinguishes AI-only and ambiguous entries, and supports corrections and scope narrowing", async ({
  page,
}) => {
  let review = makeReview();

  await page.route("**/api/inbox", (route) =>
    route.fulfill({ json: { items: [], review_identity: { workspace_id: WORKSPACE } } }),
  );
  await page.route("**/api/research-methods/scope", async (route) => {
    const body = route.request().postDataJSON();
    review = makeReview({
      period: body.period,
      included_sources: body.included_sources,
      examples: body.period === "7d" ? [] : review.examples,
      summaries: body.period === "7d" ? [] : review.summaries,
      strengths: body.period === "7d" ? [] : review.strengths,
      practice_opportunities: body.period === "7d" ? [] : review.practice_opportunities,
      evidence_limits:
        body.period === "7d"
          ? [
              { code: "no_records", excluded_sources: [], count: 0 },
              { code: "privacy_boundary", excluded_sources: [], count: 0 },
            ]
          : review.evidence_limits,
    });
    await route.fulfill({ json: { workspace_id: WORKSPACE, ...body, updated_at: "2026-12-30T12:00:00Z" } });
  });
  await page.route("**/api/research-methods/override", async (route) => {
    const body = route.request().postDataJSON();
    review = {
      ...review,
      examples: review.examples.map((ex) =>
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
    await route.fulfill({ json: { override: { example_id: body.example_id, revision: 1 } } });
  });
  await page.route("**/api/research-methods*", (route) => route.fulfill({ json: review }));

  await page.goto("/#session=fixture");
  await page.evaluate(() => {
    window.location.hash = "#learning/methods";
  });
  await expect(page.getByRole("heading", { name: "Research methods review" })).toBeVisible();
  await expect(page.getByText("Observed strengths")).toBeVisible();
  await expect(page.getByText("No researcher application recorded yet.")).toBeVisible();

  // Correct ambiguous entry
  await page.getByRole("button", { name: "Correct" }).nth(2).click();
  await page.getByLabel("Researcher note").fill("Verified edge case n=0 manually.");
  await page.getByRole("button", { name: "Save correction" }).click();
  await expect(page.getByText("Verified edge case n=0 manually.")).toBeVisible();

  // Narrow time window to 7 days -> insufficient evidence displayed honestly
  await page.getByRole("button", { name: "Last 7 days" }).click();
  await expect(page.getByText("No method examples in this scope")).toBeVisible();
});
