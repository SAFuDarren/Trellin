"""Offline tests for the Paper reading workspace (#87)."""

from __future__ import annotations

from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows.workbench_project_canvas import ProjectCanvas
from research_multiplier.workflows.workbench_reading import PaperReadingWorkspace, ReadingError


def _init_workspace(tmp_path):
    ws = tmp_path / "workspace"
    paths.initialize_workspace(ws)
    return ws


def test_multi_source_ingest_deduplicates_and_computes_project_relevance(tmp_path):
    ws = _init_workspace(tmp_path)
    reading = PaperReadingWorkspace(ws, settings_file=tmp_path / "reading.sqlite3")
    claim_id = str(uuid4())
    claims = [{"id": claim_id, "title": "Planar Anderson localization spectral lower bound"}]

    first = reading.ingest_paper(
        {
            "title": "Spectral Lower Bounds for Planar Anderson Operators",
            "authors": "A. Researcher, B. Collaborator",
            "source": "arXiv",
            "source_id": "arXiv:2611.09773v1",
            "version": "v1",
            "core_claim": "Establishes a spectral lower bound for planar Anderson localization.",
            "method_summary": "Multi-scale box bridge reduction.",
        },
        claims=claims,
    )
    assert first["deduplicated"] is False
    assert first["paper"]["relevance_score"] > 0
    assert first["paper"]["relevant_claim_ids"] == [claim_id]

    # Same paper arriving from Crossref/arXiv v2 groups duplicates instead of creating a second card.
    second = reading.ingest_paper(
        {
            "title": "Spectral Lower Bounds for Planar Anderson Operators",
            "source": "Crossref",
            "source_id": "arXiv:2611.09773v2",
            "version": "v2",
            "core_claim": "Establishes a spectral lower bound for planar Anderson localization.",
            "result_summary": "Improves constant factor by 2x.",
        },
        claims=claims,
    )
    assert second["deduplicated"] is True
    assert second["paper"]["id"] == first["paper"]["id"]
    assert len(second["paper"]["duplicate_sources"]) == 2
    assert second["paper"]["version"] == "v2"
    assert second["paper"]["result_summary"] == "Improves constant factor by 2x."


def test_triage_progress_remarks_suggestions_and_idea_promotion_persist(tmp_path):
    ws = _init_workspace(tmp_path)
    reading_db = tmp_path / "reading.sqlite3"
    reading = PaperReadingWorkspace(ws, settings_file=reading_db)
    canvas = ProjectCanvas(ws, settings_file=tmp_path / "canvas.sqlite3")
    claim_id = str(uuid4())

    source = reading.save_source(
        {"name": "arXiv math.SP daily", "source_type": "arxiv", "topics": ["spectral theory", "anderson"]}
    )
    assert source["source"]["digest_enabled"] is True

    ingested = reading.ingest_paper(
        {
            "title": "Box Bridge Estimates in Spectral Theory",
            "source": "arXiv",
            "source_id": "arXiv:2612.00001v1",
            "version": "v1",
            "core_claim": "Derives box bridge estimates under bounded disorder.",
        },
        claims=[{"id": claim_id, "title": "Box bridge estimates"}],
    )
    paper_id = ingested["paper"]["id"]

    # Triage to deep_read and persist reading position & progress.
    triaged = reading.triage_paper(
        {
            "paper_id": paper_id,
            "triage_state": "deep_read",
            "progress_percent": 45,
            "last_position": "Section 3.2, p. 11",
        }
    )
    assert triaged["paper"]["progress_percent"] == 45
    assert triaged["paper"]["last_position"] == "Section 3.2, p. 11"
    assert triaged["paper"]["position_version"] == "v1"

    # Add an anchored remark (explicitly separated from paper claim and idea).
    remarked = reading.add_remark(
        {
            "paper_id": paper_id,
            "kind": "remark",
            "anchor": "Theorem 3.4, p. 11",
            "text": "Could relax the uniform bound assumption for our main lemma.",
        }
    )
    assert remarked["remark"]["anchor"] == "Theorem 3.4, p. 11"
    assert len(remarked["paper"]["remarks"]) == 1

    # Reopen workspace from fresh instance: verify position, remark, and grounded suggestions.
    reopened = PaperReadingWorkspace(ws, settings_file=reading_db)
    snap = reopened.snapshot()
    assert snap["papers"][0]["last_position"] == "Section 3.2, p. 11"
    assert snap["papers"][0]["remarks"][0]["anchor"] == "Theorem 3.4, p. 11"
    kinds = {s["kind"] for s in snap["suggestions"]}
    assert "revisit_passage" in kinds
    assert "open_question" in kinds

    # Promote to a real #83 ProjectCanvas idea with citation provenance and backlink.
    promoted = reopened.promote_to_idea(
        {
            "paper_id": paper_id,
            "title": "Relax uniform disorder bound in box bridge",
            "note": "Test in Lean with weaker hypothesis.",
            "relation": "extension",
            "anchor_claim_id": claim_id,
        },
        project_canvas=canvas,
        validate_claims=lambda ids: set(ids),
    )
    assert promoted["idea"]["anchor_claim_id"] == claim_id
    assert "Box Bridge Estimates" in promoted["idea"]["note"]
    assert "Theorem 3.4, p. 11" in promoted["idea"]["note"]
    assert promoted["paper"]["linked_ideas"][0]["idea_id"] == promoted["idea"]["id"]
    assert len(canvas.ideas()["ideas"]) == 1


def test_reading_validation_rejects_bad_urls_and_invalid_triage(tmp_path):
    ws = _init_workspace(tmp_path)
    reading = PaperReadingWorkspace(ws, settings_file=tmp_path / "reading.sqlite3")
    with pytest.raises(ReadingError, match="reading.invalid_url"):
        reading.ingest_paper(
            {
                "title": "Bad URL paper",
                "source": "manual",
                "landing_url": "javascript:alert(1)",
                "core_claim": "Claim",
            }
        )
    with pytest.raises(ReadingError, match="reading.invalid"):
        reading.triage_paper({"paper_id": str(uuid4()), "triage_state": "invalid"})
    with pytest.raises(ReadingError, match="reading.not_found"):
        reading.add_remark({"paper_id": str(uuid4()), "text": "Orphan note"})
