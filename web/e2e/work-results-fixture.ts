import type { EvidenceDetail } from "../src/api/workResults";

const SOURCE = "10000000-0000-4000-8000-000000000002";
const SEARCH = "10000000-0000-4000-8000-000000000003";
const ASSESSMENT = "10000000-0000-4000-8000-000000000004";
const UNCOMPARED = "10000000-0000-4000-8000-000000000005";

export const LEAN_TYPE = "∀ p : Prop, p → p";
export const SEARCH_SCOPE = "Fixture index, searched for propositional reflexivity";

export function resultReviewMetadata(
  evidenceId: string,
  date: string,
): Required<Pick<EvidenceDetail, "source_fidelity" | "literature">> {
  const source = {
    id: SOURCE,
    identifier: "doi:10.1234/fixture",
    title: "Compared fixture source",
    locator: "Lemma 2",
    excerpt: "The synthetic lemma assumes an additional proposition.",
    retired: true,
    confirmed_by: "Fixture reviewer",
    confirmed_at: date,
    recorded_at: date,
    source_sha256: "a".repeat(64),
    archive_sha256: "b".repeat(64),
  };
  const review = {
    id: ASSESSMENT,
    scope: "claim",
    evidence_id: null,
    assessment: "not_found",
    status: "superseded",
    search_scope: SEARCH_SCOPE,
    comparison: null,
    actor_ref: "Fixture reviewer",
    recorded_at: date,
    search_ids: [SEARCH],
    source_ids: [],
  };

  return {
    source_fidelity: { status: "not_recorded" },
    literature: {
      available: true,
      claim_sources: [source, { ...source, id: UNCOMPARED, title: "Uncompared fixture source", retired: false }],
      reviews: [
        {
          ...review,
          id: "10000000-0000-4000-8000-000000000006",
          scope: "evidence",
          evidence_id: evidenceId,
          assessment: "distinct",
          status: "needs_review",
          comparison: "The compared original has one more premise.",
          source_ids: [SOURCE],
        },
        review,
      ],
    },
  };
}
