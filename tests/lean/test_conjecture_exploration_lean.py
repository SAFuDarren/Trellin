# SPDX-License-Identifier: Apache-2.0
"""Native Lean 4.19 + PostgreSQL 18 end-to-end test for #79 outside the max-flow template."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace

import pytest

from research_multiplier import final_lean_local, general_lean
from research_multiplier.model_adapters import AdapterReply, ModelCapabilities
from research_multiplier.storage import paths
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import (
    conjecture_exploration as ce,
    lean_workflow,
    research_progress,
    research_resume,
)
from tests._native_db import disposable_project_logins


pytestmark = pytest.mark.lean
ACTOR = "Native conjecture researcher"
REASON = "Reviewed approved basis, refined Lean conjecture, and authorized proof task."


def _write_snapshot(root: Path) -> Path:
    env_name = "b2c3d4e"
    env_rev = "b2c3d4e" + "0" * 33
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
                "id": "fp-nat-add-zero",
                "env": env_name,
                "theorem_name": "Nat.add_zero",
                "title": "Right additive identity on Nat",
                "status": "Proved",
                "solutions": [{"status": "ACCEPTED", "proof_type": "prove", "sha256": "b" * 64}],
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return root


def test_open_lean_question_to_confirmed_statement_and_verified_proof_with_scope_drift_and_resume(
    tmp_path, monkeypatch
):
    snapshot = _write_snapshot(tmp_path / "fp")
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

            # 1. Record and approve a Lean Core research basis (outside the max-flow template).
            with Store() as store:
                basis_body = {
                    "kind": "hypothesis",
                    "natural": "Baseline arithmetic reflexivity holds for zero.",
                    "formal": {"lean": {"proposition": "(0 : Nat) = 0"}},
                    "source": {"kind": "human_entry", "title": "Arithmetic basis", "location": "Def 1"},
                }
                (basis_row,) = store.query(
                    "human",
                    "SELECT * FROM rm.propose_formal_item(%s,%s)",
                    "nat:zero-refl",
                    store.json(basis_body),
                )
                store.query(
                    "human",
                    "SELECT rm.approve_formal_item(%s,%s,%s,%s)",
                    basis_row["id"],
                    basis_row["version_sha256"],
                    ACTOR,
                    REASON,
                )
                store.query(
                    "human",
                    "SELECT rm.release_formal_item(%s,%s,%s,%s)",
                    basis_row["id"],
                    basis_row["version_sha256"],
                    ACTOR,
                    "Explicitly release public synthetic basis item.",
                )
                basis_id = str(basis_row["id"])

                (frame,) = store.query(
                    "human",
                    "SELECT * FROM rm.create_research_goal(%s)",
                    store.json(
                        {
                            "title": "Right additive identity on Nat",
                            "domain": "lean-core",
                            "objective": "Find and verify a concrete additive identity conjecture over Nat.",
                            "sensitivity": "public",
                            "basis_version_ids": [basis_id],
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

                # 2. Explore with local + Formalpedia retrieval and low-cost discriminating checks.
                def explore_model(*_args, **_kwargs):
                    return SimpleNamespace(
                        output={
                            "proposals": [
                                {
                                    "statement": "Every natural number equals zero.",
                                    "formal": {"lean": {"proposition": "∀ n : Nat, n = 0"}},
                                    "basis_version_ids": [basis_id],
                                    "unknowns": ["Unchecked against nonzero Nat."],
                                    "discriminating_check_idea": "Check n = 1.",
                                },
                                {
                                    "statement": "Every natural number satisfies n + 0 = n.",
                                    "formal": {"lean": {"proposition": "∀ n : Nat, n + 0 = n"}},
                                    "basis_version_ids": [basis_id],
                                    "unknowns": ["Requires native Lean 4 kernel verification."],
                                    "discriminating_check_idea": "Check small n and definitional equality.",
                                },
                            ]
                        },
                        metadata={"provider": "fixture", "model": "fixture-explore", "parameters": {}},
                        transcript={"messages": []},
                    )

                explored = ce.explore_conjectures(
                    store,
                    frame["id"],
                    query="additive identity",
                    formalpedia_snapshot=snapshot,
                    use_model=True,
                    complete=explore_model,
                )
                assert len(explored["context"]["formalpedia"]["matches"]) == 1
                cards = explored["comparison"]["candidates"]
                bad_card = next(c for c in cards if "equals zero" in c["statement"])
                good_card = next(c for c in cards if "n + 0 = n" in c["statement"])
                assert bad_card["discriminating_check"]["status"] == "counterexample_found"
                assert good_card["discriminating_check"]["status"] == "no_counterexample_found"

                # 3. Reject false candidate, refine good candidate, fork side result, then select refined conjecture.
                ce.reject_candidate(
                    store, bad_card["id"], bad_card["sha256"], actor=ACTOR, reason="Counterexample found."
                )
                refined = ce.refine_candidate(
                    store,
                    good_card["id"],
                    good_card["sha256"],
                    statement="Every natural number satisfies n + 0 = n and n = n.",
                    formal={"lean": {"proposition": "(∀ n : Nat, n + 0 = n) ∧ (∀ n : Nat, n = n)"}},
                    actor=ACTOR,
                    reason="Combine right identity and reflexivity under the approved basis.",
                    basis_version_ids=[basis_id],
                )["refined"]

                side = ce.create_side_result(
                    store,
                    frame["id"],
                    title="Standalone reflexivity side lemma",
                    objective="Keep standalone reflexivity as an independent draft.",
                    source_conjecture_id=good_card["id"],
                    actor=ACTOR,
                    reason="Independent side result.",
                )
                assert side["can_advance"] is True

                (selection,) = store.query(
                    "human",
                    "SELECT * FROM rm.select_research_conjecture(%s,%s,%s,%s)",
                    refined["id"],
                    refined["conjecture_sha256"],
                    ACTOR,
                    REASON,
                )
                claim_id = str(selection["claim_id"])
                packet_id = str(selection["packet_id"])

                # Resume snapshot surfaces the newly frozen claim before Lean confirmation.
                before_lean = research_resume.snapshot(store, claim_id)
                assert before_lean["status"] == "open"

            # 4. Propose and confirm the Lean statement, verify scope drift rejection, then advance proof task!
            statement = general_lean.propose(packet_id)
            lean_workflow.confirm(statement["id"], statement["version"], statement["statement_sha256"], ACTOR, REASON)

            # Scope drift check: a proof for a different proposition (True) is rejected by the native Lean 4.19 kernel!
            drifted_proof = {"format_version": 1, "proof": {"trivial": True}}
            with pytest.raises((ValueError, OSError)):
                final_lean_local.check(statement["id"], drifted_proof, workspace / "lean-scope-drift")

            # Authorize a bounded proof policy and run the regular proof worker through native Lean 4.19.
            class _ProofAdapter:
                capabilities = ModelCapabilities(output_token_limit_enforced=True)

                def complete(self, request):
                    proof = {
                        "action": "proof",
                        "proof": {
                            "intro": {
                                "count": 1,
                                "body": {
                                    "and": [
                                        {"intro": {"count": 1, "body": {"rfl": True}}},
                                        {"intro": {"count": 1, "body": {"rfl": True}}},
                                    ]
                                },
                            }
                        },
                    }
                    return AdapterReply(text=json.dumps(proof), model_id=request["model_id"])

            adapter_mod_name = "conjecture_exploration_lean_fixture_adapter"
            adapter_mod = ModuleType(adapter_mod_name)
            adapter_mod.factory = lambda _: _ProofAdapter()
            monkeypatch.setitem(sys.modules, adapter_mod_name, adapter_mod)
            for key, value in {
                "PROVIDER": "conjecture-fixture",
                "MODEL": "conjecture-fixture-v1",
                "FAMILY": "conjecture-fixture",
                "ADAPTER": f"{adapter_mod_name}:factory",
            }.items():
                monkeypatch.setenv("RESEARCH_MULTIPLIER_LEAN_AUTHOR_" + key, value)

            policy = research_progress.propose(
                {
                    "actions": ["lean"],
                    "metric": "exact-closure",
                    "packet_id": packet_id,
                    "lean_statement_id": str(statement["id"]),
                    "lean_model_rounds": 1,
                }
            )
            research_progress.approve(policy["id"], policy["policy_sha256"], ACTOR, REASON)

            with monkeypatch.context() as worker:
                worker.delenv("RM_HUMAN_DSN")
                delivery = research_progress.advance_cycle("combined", 1, [policy["id"]], 1)
            assert not delivery["errors"]
            (run,) = delivery["lean_runs"]
            assert run["status"] == "awaiting_evidence_review"
            assert run["evidence_id"]

            # 5. Resume after proof work shows pending evidence review and motivating goal intact with side result.
            with Store() as store:
                after_proof = research_resume.snapshot(store, claim_id)
                assert after_proof["status"] == "open"
                assert after_proof["next"]["action"] == "review_evidence"
                sides = ce.list_side_results(store, frame["id"])
                assert len(sides) == 1
                assert sides[0]["motivating_claim_id"] == claim_id
                assert sides[0]["approved_at"] is None
