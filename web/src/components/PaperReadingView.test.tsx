import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { I18nextProvider } from "react-i18next";
import { beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../i18n";
import type { PaperReadingSnapshot } from "../api/reading";
import { PaperReadingView } from "./PaperReadingView";

const SAMPLE: PaperReadingSnapshot = {
  workspace_id: "w-1",
  sources: [
    {
      id: "s-1",
      name: "arXiv math.SP daily",
      source_type: "arxiv",
      topics: ["spectral theory"],
      digest_enabled: true,
      updated_at: "2026-12-01T00:00:00Z",
    },
  ],
  counts: { unread: 1, deep_read: 1, skipped: 0, finished: 0 },
  suggestions: [
    {
      id: "revisit:p-2",
      kind: "revisit_passage",
      paper_id: "p-2",
      paper_title: "Box Bridge Estimates",
      anchor: "Section 3, p. 7",
      reason: "Resume at Section 3, p. 7 (40% read, v1).",
    },
  ],
  papers: [
    {
      id: "p-1",
      canonical_key: "arxiv:2611.09773",
      title: "Planar Anderson Localization Bounds",
      authors: "A. Researcher",
      source: "arXiv",
      source_id: "arXiv:2611.09773v2",
      version: "v2",
      published_at: "2026-11-20",
      landing_url: "",
      core_claim: "Establishes spectral lower bounds for planar Anderson operators.",
      method_summary: "Multi-scale box bridge reduction.",
      result_summary: "Improves constant factor.",
      duplicate_sources: [
        { source: "arXiv", source_id: "arXiv:2611.09773v1", version: "v1" },
        { source: "Crossref", source_id: "arXiv:2611.09773v2", version: "v2" },
      ],
      relevance_score: 80,
      relevant_claim_ids: ["11111111-1111-4111-8111-111111111111"],
      relevance_reason: "Matches project claim 'Planar Anderson' (anderson, spectral)",
      triage_state: "unread",
      progress_percent: 0,
      last_position: "",
      position_version: "v2",
      linked_ideas: [],
      remarks: [],
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    },
    {
      id: "p-2",
      canonical_key: "arxiv:2612.00001",
      title: "Box Bridge Estimates",
      authors: "B. Author",
      source: "arXiv",
      source_id: "arXiv:2612.00001v1",
      version: "v1",
      published_at: "2026-12-01",
      landing_url: "",
      core_claim: "Derives box bridge estimates under bounded disorder.",
      method_summary: "",
      result_summary: "",
      duplicate_sources: [{ source: "arXiv", source_id: "arXiv:2612.00001v1", version: "v1" }],
      relevance_score: 50,
      relevant_claim_ids: [],
      relevance_reason: "",
      triage_state: "deep_read",
      progress_percent: 40,
      last_position: "Section 3, p. 7",
      position_version: "v1",
      linked_ideas: [
        {
          idea_id: "idea-1",
          title: "Relax uniform disorder bound",
          anchor_claim_id: "11111111-1111-4111-8111-111111111111",
          created_at: "2026-12-01T01:00:00Z",
        },
      ],
      remarks: [
        {
          id: "rem-1",
          paper_id: "p-2",
          kind: "remark",
          anchor: "Theorem 2.1, p. 5",
          text: "Check whether hypothesis H1 is necessary.",
          created_at: "2026-12-01T00:30:00Z",
        },
      ],
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    },
  ],
};

function renderView() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <I18nextProvider i18n={i18n}>
        <PaperReadingView session="fixture" />
      </I18nextProvider>
    </QueryClientProvider>,
  );
}

describe("PaperReadingView (#87)", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
    vi.restoreAllMocks();
  });

  it("renders PaperScroll cards with grouped sources, project relevance, and 4 triage actions", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(SAMPLE), { status: 200 }));
    renderView();

    expect(await screen.findByText("Planar Anderson Localization Bounds")).toBeTruthy();
    expect(screen.getByText("2 sources grouped")).toBeTruthy();
    expect(screen.getByText("80% project match")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Skip" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Save to deep read" })).toBeTruthy();
    expect(screen.getAllByRole("link", { name: "Ask Agent" }).length).toBeGreaterThan(0);
    expect(screen.getAllByRole("button", { name: "Promote to idea" }).length).toBeGreaterThan(0);
  });

  it("opens deep read from a grounded suggestion and separates paper claim, remarks, and linked ideas", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(SAMPLE), { status: 200 }));
    renderView();

    const openSuggestion = await screen.findByRole("button", { name: "Open source context" });
    fireEvent.click(openSuggestion);

    expect(await screen.findByRole("region", { name: "Deep read and annotations" })).toBeTruthy();
    expect(screen.getByDisplayValue("Section 3, p. 7")).toBeTruthy();
    expect(screen.getByText("Theorem 2.1, p. 5")).toBeTruthy();
    expect(screen.getByText("Check whether hypothesis H1 is necessary.")).toBeTruthy();
    expect(screen.getByText("Relax uniform disorder bound")).toBeTruthy();
  });
});
