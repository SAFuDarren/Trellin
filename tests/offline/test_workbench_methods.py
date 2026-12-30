"""Offline tests for workspace-scoped research methods review (#134)."""

from datetime import datetime, timezone

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.local_settings import private_database, settings_directory
from research_multiplier.workflows import workbench_methods


class _FakeStore:
    def __init__(self, *, turns=None, decisions=None, evidence=None, claims=None):
        self.turns = turns or []
        self.decisions = decisions or []
        self.evidence = evidence or []
        self.claims = claims or []

    def query(self, _role, sql, *_args):
        normalized = " ".join(sql.split())
        if "to_regclass('rm.visible_conversation_turns')" in normalized:
            return [{"installed": True}]
        if "to_regclass('rm.decisions')" in normalized:
            return [{"installed": True}]
        if "to_regclass('rm.evidence')" in normalized:
            return [{"installed": True}]
        if "to_regclass('rm.claims')" in normalized:
            return [{"installed": True}]
        if "FROM rm.visible_conversation_turns" in normalized:
            return list(self.turns)
        if "FROM rm.decisions" in normalized:
            return list(self.decisions)
        if "FROM rm.evidence" in normalized:
            return list(self.evidence)
        if "FROM rm.claims" in normalized:
            return list(self.claims)
        return []


def _seed_canvas_note(workspace_id, note_id, title, note, *, anchor_claim_id=None, updated_at="2026-12-20T10:00:00Z"):
    with private_database(settings_directory() / "project-canvas.sqlite3", write=True) as db:
        assert db is not None
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS canvas_ideas (
                workspace_id TEXT NOT NULL,
                id TEXT NOT NULL,
                title TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                relation TEXT NOT NULL DEFAULT 'note',
                anchor_claim_id TEXT,
                related_claim_ids TEXT NOT NULL DEFAULT '[]',
                x REAL,
                y REAL,
                updated_at TEXT NOT NULL,
                revision INTEGER NOT NULL DEFAULT 1,
                archived INTEGER NOT NULL DEFAULT 0,
                linked_offer_ids TEXT NOT NULL DEFAULT '[]',
                proof_node_id TEXT,
                PRIMARY KEY (workspace_id, id)
            )
            """
        )
        db.execute(
            """
            INSERT INTO canvas_ideas (workspace_id, id, title, note, anchor_claim_id, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (workspace_id, note_id, title, note, anchor_claim_id, updated_at),
        )


def _setup_workspace(tmp_path, monkeypatch, name="project-a"):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    ws = tmp_path / name
    paths.initialize_workspace(ws)
    return ws, workbench_methods.ResearchMethods(ws)


def test_synthetic_history_repeated_ai_only_ambiguous_and_project_isolation(tmp_path, monkeypatch):
    ws_a, methods_a = _setup_workspace(tmp_path, monkeypatch, "project-a")
    ws_b = tmp_path / "project-b"
    paths.initialize_workspace(ws_b)
    methods_b = workbench_methods.ResearchMethods(ws_b)

    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    claim_1 = "11111111-1111-4111-8111-111111111111"
    claim_2 = "22222222-2222-4222-8222-222222222222"
    thread_1 = "33333333-3333-4333-8333-333333333333"
    thread_2 = "44444444-4444-4444-8444-444444444444"

    # Seed notes in Project A and a separate note in Project B (must never leak!)
    _seed_canvas_note(
        methods_a.workspace_id,
        "note-a1",
        "Counterexample note on compactness",
        "Constructed a counterexample showing the unweighted bound fails for k = 2.",
        anchor_claim_id=claim_2,
        updated_at="2026-12-26T09:00:00Z",
    )
    _seed_canvas_note(
        methods_b.workspace_id,
        "note-b1",
        "Separate project secret note",
        "Tested an assumption in another confidential project and found it broke.",
        updated_at="2026-12-28T09:00:00Z",
    )

    store_a = _FakeStore(
        claims=[
            {"id": claim_1, "title": "Main convergence lemma", "status": "open"},
            {"id": claim_2, "title": "Compactness bound", "status": "open"},
        ],
        turns=[
            # Repeated use #1: researcher applies counterexample search in conversation
            {
                "turn_id": "turn-1",
                "thread_id": thread_1,
                "thread_title": "Stability check on convergence",
                "claim_id": claim_1,
                "position": 1,
                "text": "I constructed a small counterexample on n=3 and found the unnormalized claim fails.",
                "reply": "That counterexample narrows the domain to normalized kernels.",
                "accepted_at": "2026-12-25T10:00:00Z",
                "finished_at": "2026-12-25T10:01:00Z",
            },
            # AI-only suggestion: matched_comparison proposed only by AI, never adopted by researcher
            {
                "turn_id": "turn-2",
                "thread_id": thread_1,
                "thread_title": "Stability check on convergence",
                "claim_id": claim_1,
                "position": 2,
                "text": "What should we check next before writing the proof?",
                "reply": "You could run a matched comparison against the standard baseline under the same budget.",
                "accepted_at": "2026-12-27T10:00:00Z",
                "finished_at": "2026-12-27T10:01:00Z",
            },
            # Ambiguous example: hedged mention without concrete application or evaluation
            {
                "turn_id": "turn-3",
                "thread_id": thread_2,
                "thread_title": "Early sketch notes",
                "claim_id": None,
                "position": 1,
                "text": "Maybe there are some boundary cases here later, not sure yet.",
                "reply": "We can revisit that once the main statement is settled.",
                "accepted_at": "2026-12-28T10:00:00Z",
                "finished_at": "2026-12-28T10:01:00Z",
            },
        ],
        decisions=[
            {
                "id": "dec-1",
                "claim_id": claim_1,
                "claim_title": "Main convergence lemma",
                "action": "return",
                "decided_by": "human",
                "reason": "Returned after evaluating a counterexample on non-symmetric transition matrices.",
                "decided_at": "2026-12-29T08:00:00Z",
            }
        ],
    )

    report_a = methods_a.review(store_a, now=now)
    assert report_a["workspace_id"] == methods_a.workspace_id
    assert report_a["privacy_notice"] == "local_only_requires_approval"

    # Zero leakage from Project B
    assert all("confidential" not in ex["source_excerpt"] for ex in report_a["examples"])
    assert all(ex["source_id"] != "note-b1" for ex in report_a["examples"])

    # Repeated counterexample_search across conversation + note + decision -> observed_strength
    strength_techs = {s["technique"]: s for s in report_a["strengths"]}
    assert "counterexample_search" in strength_techs
    assert strength_techs["counterexample_search"]["applied_or_evaluated_count"] == 3
    assert strength_techs["counterexample_search"]["distinct_contexts"] == 2
    assert len(strength_techs["counterexample_search"]["example_ids"]) == 3

    by_tech = {s["technique"]: s for s in report_a["summaries"]}
    assert by_tech["counterexample_search"]["status"] == "observed_strength"
    assert by_tech["matched_comparison"]["status"] == "suggested_only"
    assert by_tech["boundary_analysis"]["status"] == "insufficient_evidence"

    # Verify researcher vs AI contributions and provenance links
    ai_only = [ex for ex in report_a["examples"] if ex["technique"] == "matched_comparison"]
    assert len(ai_only) == 1
    assert ai_only[0]["engagement"] == "suggested_only"
    assert ai_only[0]["researcher_contribution"] == ""
    assert "matched comparison" in ai_only[0]["ai_contribution"].lower()
    assert ai_only[0]["outcome_supported"] is False
    assert ai_only[0]["source_href"] == f"#chat/{thread_1}"

    ambiguous = [ex for ex in report_a["examples"] if ex["technique"] == "boundary_analysis"]
    assert len(ambiguous) == 1
    assert ambiguous[0]["engagement"] == "ambiguous"

    # Evidence limits honestly flag AI-only suggestions, ambiguous examples, and privacy boundary
    limit_codes = {lim["code"] for lim in report_a["evidence_limits"]}
    assert {"ai_only_suggestions", "ambiguous_examples", "privacy_boundary"}.issubset(limit_codes)

    # Practice opportunity targets the AI-suggested untested matched_comparison in context
    assert len(report_a["practice_opportunities"]) >= 1
    opp = report_a["practice_opportunities"][0]
    assert opp["technique"] == "matched_comparison"
    assert opp["basis"] == "ai_suggested_untested"
    assert opp["target_href"] == f"#chat/{thread_1}"

    # Project B sees only its own note and nothing from Project A
    report_b = methods_b.review(_FakeStore(), now=now)
    assert len(report_b["examples"]) == 1
    assert report_b["examples"][0]["source_id"] == "note-b1"
    assert report_b["examples"][0]["technique"] == "assumption_testing"


def test_corrections_removal_scope_narrowing_and_insufficient_evidence(tmp_path, monkeypatch):
    _ws, methods = _setup_workspace(tmp_path, monkeypatch, "project-edit")
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    store = _FakeStore(
        turns=[
            {
                "turn_id": "turn-old",
                "thread_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "thread_title": "Older check",
                "claim_id": None,
                "position": 1,
                "text": "I tested the assumption on small graphs and confirmed it held.",
                "reply": "",
                "accepted_at": "2026-11-01T10:00:00Z",
                "finished_at": "2026-11-01T10:01:00Z",
            },
            {
                "turn_id": "turn-amb",
                "thread_id": "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
                "thread_title": "Recent sketch",
                "claim_id": None,
                "position": 1,
                "text": "Maybe we should think about boundary cases, not sure.",
                "reply": "",
                "accepted_at": "2026-12-28T10:00:00Z",
                "finished_at": "2026-12-28T10:01:00Z",
            },
        ]
    )

    initial = methods.review(store, now=now)
    amb_ex = next(ex for ex in initial["examples"] if ex["technique"] == "boundary_analysis")
    assert amb_ex["engagement"] == "ambiguous"

    # Researcher corrects the ambiguous example to applied with an explicit outcome and note
    saved = methods.save_override(
        {
            "example_id": amb_ex["id"],
            "engagement": "applied",
            "summary": "Checked n=0 and n=1 degenerate cases explicitly.",
            "outcome": "Confirmed the invariant fails at n=0.",
            "outcome_supported": True,
            "researcher_note": "Verified on paper after the chat.",
        }
    )
    assert saved["override"]["revision"] == 1

    # Optimistic concurrency conflict check
    with pytest.raises(workbench_methods.ResearchMethodError, match="research_methods.conflict"):
        methods.save_override({"example_id": amb_ex["id"], "revision": 99, "engagement": "evaluated"})

    after_edit = methods.review(store, now=now)
    edited = next(ex for ex in after_edit["examples"] if ex["id"] == amb_ex["id"])
    assert edited["corrected"] is True
    assert edited["engagement"] == "applied"
    assert edited["outcome_supported"] is True
    assert edited["researcher_note"] == "Verified on paper after the chat."

    # Remove entry -> excluded from default review, visible when include_removed=True
    methods.set_removed({"example_id": amb_ex["id"], "removed": True, "revision": 1})
    after_remove = methods.review(store, now=now)
    assert after_remove["removed_count"] == 1
    assert all(ex["id"] != amb_ex["id"] for ex in after_remove["examples"])

    with_removed = methods.review(store, include_removed=True, now=now)
    assert any(ex["id"] == amb_ex["id"] and ex["removed"] is True for ex in with_removed["examples"])

    # Narrow scope to 7d and exclude conversations -> no records + honest narrow_sources & no_records limits
    methods.save_scope({"period": "7d", "included_sources": ["note", "decision"]})
    narrowed = methods.review(store, now=now)
    assert narrowed["period"] == "7d"
    assert narrowed["included_sources"] == ["note", "decision"]
    assert narrowed["examples"] == []
    assert narrowed["strengths"] == []
    assert narrowed["practice_opportunities"] == []
    codes = {lim["code"] for lim in narrowed["evidence_limits"]}
    assert {"narrow_sources", "no_records", "privacy_boundary"}.issubset(codes)

    # Restore removed entry and broaden scope back
    methods.set_removed({"example_id": amb_ex["id"], "removed": False})
    methods.save_scope({"period": "90d", "included_sources": ["conversation", "note", "decision", "artifact"]})
    restored = methods.review(store, now=now)
    assert restored["removed_count"] == 0
    assert any(ex["id"] == amb_ex["id"] for ex in restored["examples"])
