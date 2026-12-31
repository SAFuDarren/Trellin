import { expect, test } from "@playwright/test";
import type { PaperReadingSnapshot, ReadingPaper } from "../src/api/reading";

const CLAIM_ID = "11111111-1111-4111-8111-111111111111";

test("PaperScroll triage, deep-read position persistence across reload, anchored remarks, and graph idea promotion (#87)", async ({
  page,
}) => {
  const papers: ReadingPaper[] = [
    {
      id: "aaaa0000-0000-4000-8000-000000000001",
      canonical_key: "arxiv:2611.09773",
      title: "Planar Anderson Spectral Lower Bounds",
      authors: "A. Researcher",
      source: "arXiv",
      source_id: "arXiv:2611.09773v2",
      version: "v2",
      published_at: "2026-11-20",
      landing_url: "",
      core_claim: "Establishes a spectral lower bound for planar Anderson operators.",
      method_summary: "Multi-scale box bridge reduction.",
      result_summary: "Improves constant factor.",
      duplicate_sources: [
        { source: "arXiv", source_id: "arXiv:2611.09773v1", version: "v1" },
        { source: "Crossref", source_id: "arXiv:2611.09773v2", version: "v2" },
      ],
      relevance_score: 85,
      relevant_claim_ids: [CLAIM_ID],
      relevance_reason: "Matches project claim (anderson, spectral)",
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
      id: "aaaa0000-0000-4000-8000-000000000002",
      canonical_key: "doi:10.1000/skip-me",
      title: "Unrelated Numerical Note",
      authors: "C. Author",
      source: "Crossref",
      source_id: "doi:10.1000/skip-me",
      version: "published",
      published_at: "2026-11-18",
      landing_url: "",
      core_claim: "Benchmarks dense matrix solvers.",
      method_summary: "",
      result_summary: "",
      duplicate_sources: [{ source: "Crossref", source_id: "doi:10.1000/skip-me", version: "published" }],
      relevance_score: 0,
      relevant_claim_ids: [],
      relevance_reason: "",
      triage_state: "unread",
      progress_percent: 0,
      last_position: "",
      position_version: "published",
      linked_ideas: [],
      remarks: [],
      created_at: "2026-12-01T00:00:00Z",
      updated_at: "2026-12-01T00:00:00Z",
    },
  ];

  function buildSnapshot(): PaperReadingSnapshot {
    const counts = {
      unread: papers.filter((p) => p.triage_state === "unread").length,
      deep_read: papers.filter((p) => p.triage_state === "deep_read").length,
      skipped: papers.filter((p) => p.triage_state === "skipped").length,
      finished: papers.filter((p) => p.triage_state === "finished").length,
    };
    const deep = papers.find((p) => p.triage_state === "deep_read" && p.last_position);
    return {
      workspace_id: "w-1",
      sources: [],
      papers,
      counts,
      suggestions: deep
        ? [
            {
              id: `revisit:${deep.id}`,
              kind: "revisit_passage",
              paper_id: deep.id,
              paper_title: deep.title,
              anchor: deep.last_position,
              reason: `Resume at ${deep.last_position} (${deep.progress_percent}% read, ${deep.version}).`,
            },
          ]
        : [],
    };
  }

  await page.route(/\/api\/reading(?:[/?]|$)/, async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    if (req.method() === "GET" && path === "/api/reading") {
      return route.fulfill({ json: buildSnapshot() });
    }
    const body = req.postDataJSON() as Record<string, unknown>;
    if (path === "/api/reading/triage") {
      const target = papers.find((p) => p.id === body.paper_id)!;
      if (typeof body.triage_state === "string")
        target.triage_state = body.triage_state as ReadingPaper["triage_state"];
      if (typeof body.progress_percent === "number") target.progress_percent = body.progress_percent;
      if (typeof body.last_position === "string") target.last_position = body.last_position;
      return route.fulfill({ json: { paper: target } });
    }
    if (path === "/api/reading/remarks") {
      const target = papers.find((p) => p.id === body.paper_id)!;
      const remark = {
        id: "rem-1",
        paper_id: target.id,
        kind: (body.kind as "remark" | "highlight" | "discussion") ?? "remark",
        anchor: String(body.anchor ?? ""),
        text: String(body.text ?? ""),
        created_at: "2026-12-01T01:00:00Z",
      };
      target.remarks.push(remark);
      return route.fulfill({ json: { remark, paper: target } });
    }
    if (path === "/api/reading/promote") {
      const target = papers.find((p) => p.id === body.paper_id)!;
      const idea = {
        id: "idea-87",
        title: String(body.title),
        note: String(body.note ?? ""),
        relation: String(body.relation ?? "related"),
        anchor_claim_id: CLAIM_ID,
      };
      target.linked_ideas.push({
        idea_id: idea.id,
        title: idea.title,
        anchor_claim_id: CLAIM_ID,
        created_at: "2026-12-01T02:00:00Z",
      });
      return route.fulfill({ json: { idea, paper: target } });
    }
    return route.fulfill({ json: buildSnapshot() });
  });

  await page.goto("/#session=fixture");
  await page.evaluate(() => {
    window.location.hash = "#library/reading";
  });

  await expect(page.getByRole("heading", { name: "Paper reading workspace", exact: true })).toBeVisible();
  await expect(page.getByText("2 sources grouped", { exact: true })).toBeVisible();
  await expect(page.getByText("85% project match", { exact: true })).toBeVisible();

  // Triage: skip second card, save first card to deep read.
  await page.getByRole("button", { name: "Skip", exact: true }).nth(1).click();
  await page.getByRole("button", { name: "Save to deep read", exact: true }).first().click();

  // Save reading position and leave an anchored remark in deep-read view.
  await page.getByLabel("Last position (section or page)").fill("Section 3.2, p. 11");
  await page.getByRole("button", { name: "Save position", exact: true }).click();
  await page.getByLabel("Passage or figure anchor").fill("Theorem 2.1, p. 5");
  await page.getByLabel("Remark", { exact: true }).fill("Weakening hypothesis H1 may simplify our reduction.");
  await page.getByRole("button", { name: "Add remark", exact: true }).click();
  await expect(page.getByText("Theorem 2.1, p. 5", { exact: true })).toBeVisible();

  // Promote to a graph-linked project idea.
  await page.getByRole("button", { name: "Promote to idea", exact: true }).click();
  await page.getByLabel("Idea title").fill("Weaken H1 using Planar Anderson reduction");
  await page.getByRole("button", { name: "Send to project graph", exact: true }).click();
  await expect(page.getByText("Weaken H1 using Planar Anderson reduction", { exact: true })).toBeVisible();

  // Reload and resume from the grounded suggestion back at the exact saved position.
  await page.reload();
  await expect(page.getByText("Saved position: Section 3.2, p. 11", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Open source context", exact: true }).click();
  await expect(page.getByLabel("Last position (section or page)")).toHaveValue("Section 3.2, p. 11");
});
