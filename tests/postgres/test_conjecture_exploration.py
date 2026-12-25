# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL 18 tests for conjecture exploration, Formalpedia leads, reject/refine, and side results (#79)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from research_multiplier.models.model_errors import ModelOutputError
from research_multiplier.storage import paths
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import conjecture_exploration as ce
from research_multiplier.workflows import workbench_goal_review
from tests._native_db import disposable_database, disposable_project_logins


pytestmark = pytest.mark.postgres
ACTOR = "Conjecture researcher"
REASON = "Reviewed approved basis, retrieved leads, and candidate wording."


def _write_snapshot(root: Path) -> Path:
    env_name = "a1b2c3d"
    env_rev = "a1b2c3d" + "0" * 33
    env_dir = root / "envs" / env_name
    env_dir.mkdir(parents=True, exist_ok=True)
    (root / "MANIFEST.json").write_text(
        json.dumps(
            {
                "license": "Apache-2.0",
                "generated_at": "2026-11-01T00:00:00Z",
                "environments": [{"dir": env_name, "mathlib_rev": env_rev, "toolchain": "leanprover/lean4:v4.19.0"}],
            }
        ),
        encoding="utf-8",
    )
    (env_dir / "index-00000.jsonl").write_text(
        json.dumps(
            {
                "id": "fp-nat-right-zero",
                "env": env_name,
                "theorem_name": "Nat.right_zero_identity",
                "title": "Natural addition right identity",
                "status": "Proved",
                "solutions": [{"status": "ACCEPTED", "proof_type": "prove", "sha256": "a" * 64}],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return root


def _approve_basis(store: Store) -> list[dict]:
    items = [
        (
            "basis:nat-zero-refl",
            {
                "kind": "hypothesis",
                "natural": "Zero equals zero in natural arithmetic.",
                "formal": {"lean": {"proposition": "(0 : Nat) = 0"}},
                "source": {"kind": "human_entry", "title": "Peano notes", "location": "Section 1"},
            },
        ),
        (
            "basis:nat-true",
            {
                "kind": "hypothesis",
                "natural": "Baseline truth hypothesis holds.",
                "formal": {"lean": {"proposition": "True"}},
            },
        ),
    ]
    approved = []
    for key, body in items:
        (saved,) = store.query("human", "SELECT * FROM rm.propose_formal_item(%s,%s)", key, store.json(body))
        store.query(
            "human",
            "SELECT rm.approve_formal_item(%s,%s,%s,%s)",
            saved["id"],
            saved["version_sha256"],
            ACTOR,
            REASON,
        )
        store.query(
            "human",
            "SELECT rm.release_formal_item(%s,%s,%s,%s)",
            saved["id"],
            saved["version_sha256"],
            ACTOR,
            "Explicitly authorize public model visibility for this synthetic basis item.",
        )
        approved.append({"id": str(saved["id"]), "version_sha256": saved["version_sha256"], "key": key})
    return approved


def _confirm_goal(
    store: Store, basis_ids: list[str], *, sensitivity: str = "public", title: str = "Natural addition identity"
) -> dict:
    (frame,) = store.query(
        "human",
        "SELECT * FROM rm.create_research_goal(%s)",
        store.json(
            {
                "title": title,
                "domain": "lean-core",
                "objective": "Identify exact natural addition right identity conjectures under the approved basis.",
                "sensitivity": sensitivity,
                "basis_version_ids": basis_ids,
            }
        ),
    )
    store.query(
        "human",
        "SELECT rm.confirm_research_goal(%s,%s,%s,%s)",
        frame["id"],
        frame["frame_sha256"],
        ACTOR,
        REASON,
    )
    return frame


def test_migration_0096_to_0097_and_full_conjecture_workflow(tmp_path, monkeypatch):
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0096")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.research_conjecture_reviews')").fetchone() == (None,)
        upgrade(dsn)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (migration_head(),)
            assert conn.execute("SELECT to_regclass('rm.research_conjecture_reviews') IS NOT NULL").fetchone() == (
                True,
            )
            assert conn.execute("SELECT to_regclass('rm.research_side_result_drafts') IS NOT NULL").fetchone() == (
                True,
            )

    snapshot = _write_snapshot(tmp_path / "formalpedia")
    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        monkeypatch.setenv("RESEARCH_MULTIPLIER_EXPLORE_PROVIDER", "fixture")
        monkeypatch.setenv("RESEARCH_MULTIPLIER_EXPLORE_MODEL", "fixture-explore")
        monkeypatch.setenv("RESEARCH_MULTIPLIER_EXPLORE_FAMILY", "fixture")
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)
            with Store() as store:
                basis = _approve_basis(store)
                basis_ids = [b["id"] for b in basis]
                goal = _confirm_goal(store, basis_ids, sensitivity="public")

                # 1. Local + Formalpedia retrieval runs offline first with zero external calls.
                ctx = ce.retrieve_context(store, goal["id"], query="natural addition", formalpedia_snapshot=snapshot)
                assert ctx["external_network_calls"] == 0
                assert ctx["retrieval_order"][0] == "local_verified_claims"
                assert len(ctx["formalpedia"]["matches"]) == 1
                assert ctx["formalpedia"]["matches"][0]["treat_as_lead"] is True
                assert ctx["goal"]["source_references"][0]["source"]["title"] == "Peano notes"

                # Workbench related work includes Formalpedia leads when RM_FORMALPEDIA_SNAPSHOT is configured.
                monkeypatch.setenv("RM_FORMALPEDIA_SNAPSHOT", str(snapshot))
                rel = workbench_goal_review.related(store, {"goal_id": str(goal["id"]), "query": "natural addition"})
                assert any(
                    m["kind"] == "formalpedia" and m["exact_key"] == "Nat.right_zero_identity" for m in rel["matches"]
                )
                monkeypatch.delenv("RM_FORMALPEDIA_SNAPSHOT")

                # 2. Convenience assumption invented by model is rejected and never admitted.
                def bad_model(*_args, **_kwargs):
                    return SimpleNamespace(
                        output={
                            "proposals": [
                                {
                                    "statement": "Needs unapproved extra hypothesis.",
                                    "formal": {"lean": {"proposition": "∀ n : Nat, n = n"}},
                                    "basis_version_ids": [*basis_ids, "00000000-0000-0000-0000-000000000099"],
                                    "unknowns": ["Unapproved hypothesis"],
                                    "discriminating_check_idea": "Check n = 0.",
                                }
                            ]
                        },
                        metadata={"provider": "fixture", "model": "fixture-explore", "parameters": {}},
                        transcript={"messages": []},
                    )

                with pytest.raises(ModelOutputError, match="approved basis"):
                    ce.explore_conjectures(
                        store,
                        goal["id"],
                        formalpedia_snapshot=snapshot,
                        use_model=True,
                        complete=bad_model,
                    )

                # 3. Structured exploration proposes distinct candidates (one false, one true).
                def good_model(*_args, **_kwargs):
                    return SimpleNamespace(
                        output={
                            "proposals": [
                                {
                                    "statement": "Every natural number equals zero.",
                                    "formal": {"lean": {"proposition": "∀ n : Nat, n = 0"}},
                                    "basis_version_ids": [basis_ids[0]],
                                    "unknowns": ["Possibly false for nonzero n."],
                                    "discriminating_check_idea": "Try n = 1.",
                                },
                                {
                                    "statement": "Adding zero on the right preserves every natural number.",
                                    "formal": {"lean": {"proposition": "∀ n : Nat, n + 0 = n"}},
                                    "basis_version_ids": basis_ids,
                                    "unknowns": ["Needs Lean kernel proof."],
                                    "discriminating_check_idea": "Check small n and reflexivity.",
                                },
                            ]
                        },
                        metadata={"provider": "fixture", "model": "fixture-explore", "parameters": {}},
                        transcript={"messages": []},
                    )

                explored = ce.explore_conjectures(
                    store,
                    goal["id"],
                    query="natural addition",
                    formalpedia_snapshot=snapshot,
                    use_model=True,
                    complete=good_model,
                )
                assert explored["proposed_count"] == 2
                cards = explored["comparison"]["candidates"]
                assert len(cards) == 2
                false_card = next(c for c in cards if "equals zero" in c["statement"])
                true_card = next(c for c in cards if "Adding zero" in c["statement"])
                assert false_card["discriminating_check"]["status"] == "counterexample_found"
                assert true_card["discriminating_check"]["status"] == "no_counterexample_found"
                assert true_card["exact_premises"][0]["source"]["title"] == "Peano notes"
                assert true_card["unknowns"] == ["Needs Lean kernel proof."]

                # Nothing is frozen before explicit selection.
                [status_before] = store.query(
                    "human", "SELECT * FROM rm.research_goal_status WHERE id = %s", goal["id"]
                )
                assert status_before["claim_id"] is None and status_before["conjecture_id"] is None

                # 4. Reject false candidate -> blocked from selection by DB trigger.
                rejected = ce.reject_candidate(
                    store,
                    false_card["id"],
                    false_card["sha256"],
                    actor=ACTOR,
                    reason="Finite screening found counterexample n = 1.",
                )
                assert rejected["disposition"] == "rejected"
                with pytest.raises(Exception):
                    store.query(
                        "human",
                        "SELECT * FROM rm.select_research_conjecture(%s,%s,%s,%s)",
                        false_card["id"],
                        false_card["sha256"],
                        ACTOR,
                        "Should fail because candidate was rejected.",
                    )

                # 5. Refine promising candidate under exact unchanged basis without freezing anything.
                refined_res = ce.refine_candidate(
                    store,
                    true_card["id"],
                    true_card["sha256"],
                    statement="Every natural number satisfies n + 0 = n and n = n.",
                    formal={"lean": {"proposition": "(∀ n : Nat, n + 0 = n) ∧ (∀ n : Nat, n = n)"}},
                    actor=ACTOR,
                    reason="Tighten statement while keeping exact approved basis.",
                    basis_version_ids=basis_ids,
                )
                assert refined_res["original"]["disposition"] == "refined"
                assert refined_res["refined"]["disposition"] == "active"

                # 6. Fork a side result leaving the motivating goal intact, and surface stale basis on retirement.
                side = ce.create_side_result(
                    store,
                    goal["id"],
                    title="Reflexivity auxiliary lemma",
                    objective="Track reflexivity separately as a reusable side result.",
                    source_conjecture_id=true_card["id"],
                    actor=ACTOR,
                    reason="Promising auxiliary lemma worth tracking separately.",
                )
                assert side["motivating_goal_id"] == str(goal["id"])
                assert side["side_goal_id"] != str(goal["id"])
                assert side["approved_at"] is None
                assert side["can_advance"] is True
                assert side["motivating_claim_id"] is None

                # Motivating goal remains completely intact.
                [status_after_side] = store.query(
                    "human", "SELECT * FROM rm.research_goal_status WHERE id = %s", goal["id"]
                )
                assert status_after_side["frame_sha256"] == status_before["frame_sha256"]
                assert status_after_side["claim_id"] is None

                # Private/restricted goal refuses public model dispatch and keeps side results restricted.
                private_goal = _confirm_goal(
                    store, basis_ids, sensitivity="restricted", title="Private conjecture goal"
                )
                with pytest.raises(ValueError):
                    ce.explore_conjectures(store, private_goal["id"], use_model=True, confirm_local=False)
                private_side = ce.create_side_result(
                    store,
                    private_goal["id"],
                    title="Private side lemma",
                    objective="Stay restricted.",
                    actor=ACTOR,
                    reason="Preserve local-only sensitivity.",
                )
                assert private_side["sensitivity"] == "restricted"

                # Retiring a basis item surfaces staleness on the side-result draft and blocks confirmation.
                store.query("human", "SELECT rm.retire_formal_item(%s,%s)", basis_ids[0], "Retire basis item.")
                listed_sides = ce.list_side_results(store, goal["id"])
                assert len(listed_sides) == 1
                assert listed_sides[0]["can_advance"] is False
                assert basis_ids[0] in listed_sides[0]["stale_basis_version_ids"]
                with pytest.raises(Exception):
                    store.query(
                        "human",
                        "SELECT rm.confirm_research_goal(%s,%s,%s,%s)",
                        side["side_goal_id"],
                        side["frame_sha256"],
                        ACTOR,
                        "Cannot confirm stale side result.",
                    )
