# SPDX-License-Identifier: Apache-2.0
"""Native Lean 4.19 + PostgreSQL 18 end-to-end bottleneck shadow evaluation, promotion, and rollback (#80)."""

from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest

from research_multiplier import final_lean_local, general_lean
from research_multiplier.domain_packages import reproducible_computation as comp
from research_multiplier.evaluations import bottleneck_shadow as bs
from research_multiplier.proof import lean_counterexamples
from research_multiplier.storage import paths
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import intake, lean_workflow
from tests._native_db import disposable_project_logins


pytestmark = pytest.mark.lean
ACTOR = "Native Lean eval researcher"
REASON = "Reviewed Lean statement, bottleneck case, and holdout proof receipts."

START_SHA = "1" * 64
CFG_SHA = "2" * 64
EFF_SHA = "3" * 64
REV_SHA = "4" * 64

CHSH_LEAN_BOUND_2 = (
    "(∀ a0 a1 b0 b1 : Fin 2, "
    "(2 * Int.ofNat a0.val - 1) * (2 * Int.ofNat b0.val - 1) "
    "+ (2 * Int.ofNat a0.val - 1) * (2 * Int.ofNat b1.val - 1) "
    "+ (2 * Int.ofNat a1.val - 1) * (2 * Int.ofNat b0.val - 1) "
    "- (2 * Int.ofNat a1.val - 1) * (2 * Int.ofNat b1.val - 1) "
    "≤ (2 : Int)) "
    "∧ ((1 : Int) * 1 + 1 * 1 + 1 * 1 - 1 * 1 = (2 : Int))"
)


def _freeze_and_confirm_lean(title: str, proposition: str) -> dict:
    target = json.dumps(
        {
            "title": title,
            "domain": "lean-core",
            "sensitivity": "public",
            "statement": proposition,
            "formal": {"lean": {"proposition": proposition}},
        }
    ).encode("utf-8")
    with Store() as store:
        preview = intake.preview_target(store, target)
        frozen = intake.freeze_target(store, target, preview["target_sha256"], ACTOR, REASON)
        draft = intake.draft(store, b'{"items":[]}', target_id=frozen["id"])
        intake.confirm(store, draft["id"], draft["intake_sha256"], {}, ACTOR, REASON)
        packet = intake.target(store, frozen["id"])
    statement = general_lean.propose(packet["packet_id"])
    lean_workflow.confirm(statement["id"], statement["version"], statement["statement_sha256"], ACTOR, REASON)
    return {
        "claim_id": packet["claim_id"],
        "packet_id": packet["packet_id"],
        "statement_id": str(statement["id"]),
        "proposition": proposition,
    }


def _spec(*, name: str, strategy: str) -> dict:
    return {
        "name": name,
        "strategy": strategy,
        "starting_state_sha256": START_SHA,
        "tools": ["lean-core", "reproducible-computation"],
        "resource_caps": {
            "max_model_calls": 4,
            "max_output_tokens": 2048,
            "timeout_seconds": 60,
            "max_rounds": 2,
        },
        "model": {
            "provider": "fixture-lean",
            "model_id": "fixture-lean-v1",
            "family": "fixture-lean",
            "capabilities": {"structured_output": True},
            "configuration_sha256": CFG_SHA,
        },
        "coordination": {"cross_claim_reuse": False},
    }


def test_recorded_lean_bottleneck_through_native_eval_promotion_and_rollback(tmp_path, monkeypatch):
    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)

            # 1. Record an authentic Lean proof rejection bottleneck in PostgreSQL via native Lean 4.19.
            dev_refl = _freeze_and_confirm_lean("Dev reflexivity bottleneck", "∀ n : Nat, n = n")
            bad_proof = {"format_version": 1, "proof": {"trivial": True}}
            with pytest.raises((ValueError, OSError)):
                final_lean_local.check(dev_refl["statement_id"], bad_proof, workspace / "lean-bad-attempt")

            # Freeze holdout Lean claims spanning decomposition/proof, refutation, unresolved, and CHSH computation.
            hold_decomp = _freeze_and_confirm_lean(
                "Holdout conjunction decomposition", "(∀ n : Nat, n = n) ∧ (∀ m : Nat, m + 0 = m)"
            )
            hold_reuse = _freeze_and_confirm_lean("Holdout missed reuse", "∀ k : Nat, k = k")
            hold_refute = _freeze_and_confirm_lean("Holdout false arithmetic claim", "∀ n : Nat, n = 0")
            hold_open = _freeze_and_confirm_lean("Holdout unresolved control", "∀ a b : Nat, a + b = b + a")
            hold_chsh = _freeze_and_confirm_lean("Holdout CHSH classical bound", CHSH_LEAN_BOUND_2)

            refute_candidate = lean_counterexamples.candidate({"consequent": "∀ n : Nat, n = 0", "antecedents": []})
            assert refute_candidate is not None
            refute_submission = {"format_version": 1, "proof": refute_candidate["proof"]}

            with Store() as store:
                # 2. Capture recorded bottleneck from the failed Lean claim + holdout claims, then review/approve.
                cases = [
                    bs.capture_from_claim(
                        store,
                        dev_refl["claim_id"],
                        case_key="dev-lean-refl",
                        category="repeated_attempts",
                        case_kind="proof",
                        expected_outcome="verified",
                        split="development",
                        actor=ACTOR,
                        note="Captured after native Lean rejected a malformed proof candidate.",
                    ),
                    bs.capture_from_claim(
                        store,
                        hold_decomp["claim_id"],
                        case_key="hold-lean-decomp",
                        category="upstream_decomposition_failure",
                        case_kind="multi_route",
                        expected_outcome="verified",
                        split="holdout",
                        actor=ACTOR,
                    ),
                    bs.capture_from_claim(
                        store,
                        hold_reuse["claim_id"],
                        case_key="hold-lean-reuse",
                        category="missed_reuse",
                        case_kind="proof",
                        expected_outcome="verified",
                        split="holdout",
                        actor=ACTOR,
                    ),
                    bs.capture_from_claim(
                        store,
                        hold_refute["claim_id"],
                        case_key="hold-lean-refute",
                        category="invalid_reduction",
                        case_kind="refutation",
                        expected_outcome="refuted",
                        split="holdout",
                        actor=ACTOR,
                    ),
                    bs.capture_from_claim(
                        store,
                        hold_open["claim_id"],
                        case_key="hold-lean-open",
                        category="costly_dead_end",
                        case_kind="unresolved",
                        expected_outcome="open",
                        split="holdout",
                        actor=ACTOR,
                    ),
                    bs.capture_from_claim(
                        store,
                        hold_chsh["claim_id"],
                        case_key="hold-lean-chsh",
                        category="repeated_attempts",
                        case_kind="computation_assisted",
                        expected_outcome="verified",
                        split="holdout",
                        actor=ACTOR,
                    ),
                ]
                assert cases[0]["source_record"]["bottleneck"]["failed_attempts"] >= 1
                for item in cases:
                    bs.review_case(
                        store,
                        item["id"],
                        decision="approved",
                        approved_sensitivity="public",
                        actor=ACTOR,
                        reason=REASON,
                    )

                dev_cases = bs.list_cases(store, split="development", review_status="approved")
                hold_cases = bs.list_cases(store, split="holdout", review_status="approved")
                pinned = bs.pin_evaluation_sets(dev_cases, hold_cases, workspace_policy="public")

            statements_by_key = {
                "dev-lean-refl": dev_refl["statement_id"],
                "hold-lean-decomp": hold_decomp["statement_id"],
                "hold-lean-reuse": hold_reuse["statement_id"],
                "hold-lean-refute": hold_refute["statement_id"],
                "hold-lean-open": hold_open["statement_id"],
                "hold-lean-chsh": hold_chsh["statement_id"],
            }
            valid_refl = {"format_version": 1, "proof": {"intro": {"count": 1, "body": {"rfl": True}}}}
            valid_conj = {
                "format_version": 1,
                "proof": {
                    "and": [
                        {"intro": {"count": 1, "body": {"rfl": True}}},
                        {"intro": {"count": 1, "body": {"rfl": True}}},
                    ]
                },
            }
            valid_chsh = {"format_version": 1, "proof": {"and": [{"decide": True}, {"decide": True}]}}

            def native_lean_runner(case, side, spec):
                key = case["case_key"]
                stmt_id = statements_by_key[key]
                out_dir = workspace / f"lean-eval-{key}-{side}-{uuid4().hex[:6]}"
                if key == "hold-lean-open":
                    return {
                        "outcome": "no_result",
                        "verified_by_checker": False,
                        "search_status": "budget_exhausted",
                        "failure_code": "search_exhausted",
                        "model_calls": 1,
                        "model_latency_ms": 20.0,
                        "verification_wait_ms": 0.0,
                        "elapsed_ms": 20.0,
                    }
                if key == "hold-lean-refute":
                    return bs.run_native_lean_check(
                        stmt_id,
                        refute_submission,
                        out_dir,
                        refute=True,
                        model_calls=1,
                        model_latency_ms=15.0,
                        input_tokens=100,
                        output_tokens=30,
                        cost_usd="0.0010",
                    )
                if key == "hold-lean-chsh":
                    comp_out = workspace / f"comp-{side}-{uuid4().hex[:6]}"
                    archive_path, archive = comp.run_computation(
                        "chsh-rational-lp", {"target_value": 2}, output_dir=comp_out
                    )
                    replayed = comp.replay_computation(archive_path)
                    assert replayed["reproducible"] is True
                    obs = bs.run_native_lean_check(
                        stmt_id,
                        valid_chsh,
                        out_dir,
                        model_calls=1 if side == "candidate" else 2,
                        model_latency_ms=12.0 if side == "candidate" else 28.0,
                        input_tokens=140,
                        output_tokens=40,
                        cost_usd="0.0012",
                    )
                    obs["computation"] = {
                        "domain": "chsh-rational-lp",
                        "result_sha256": archive["result_sha256"],
                        "reproducible": True,
                    }
                    return obs
                if key == "hold-lean-decomp":
                    submission = bad_proof if side == "baseline" else valid_conj
                    return bs.run_native_lean_check(
                        stmt_id,
                        submission,
                        out_dir,
                        model_calls=2 if side == "baseline" else 1,
                        model_latency_ms=40.0 if side == "baseline" else 18.0,
                        input_tokens=220 if side == "baseline" else 120,
                        output_tokens=70 if side == "baseline" else 35,
                        cost_usd="0.0022" if side == "baseline" else "0.0011",
                        pending_decisions=1 if side == "baseline" else 0,
                    )
                if key == "hold-lean-reuse":
                    submission = bad_proof if side == "baseline" else valid_refl
                    return bs.run_native_lean_check(
                        stmt_id,
                        submission,
                        out_dir,
                        model_calls=2 if side == "baseline" else 1,
                        model_latency_ms=35.0 if side == "baseline" else 14.0,
                        input_tokens=180 if side == "baseline" else 90,
                        output_tokens=50 if side == "baseline" else 25,
                        cost_usd="0.0018" if side == "baseline" else "0.0009",
                        pending_decisions=1 if side == "baseline" else 0,
                    )
                # dev-lean-refl
                return bs.run_native_lean_check(
                    stmt_id,
                    bad_proof if side == "baseline" else valid_refl,
                    out_dir,
                    model_calls=1,
                    model_latency_ms=16.0,
                )

            base_spec = _spec(name="baseline-legacy", strategy="legacy")
            cand_spec = _spec(name="candidate-ranked", strategy="ranked")

            # 3. Run paired development and holdout evaluations through native Lean 4.19.
            dev_report = bs.run_paired_evaluation(
                pinned,
                split="development",
                baseline_spec=base_spec,
                candidate_spec=cand_spec,
                runner=native_lean_runner,
                archive_report=True,
            )
            assert dev_report["totals"]["candidate"]["verified_progress"]["verified"] == 1
            assert dev_report["totals"]["baseline"]["failures"]["proof_failures"] == 1
            assert dev_report["totals"]["candidate"]["timing"]["verification_wait_ms"] > 0

            hold_report = bs.run_paired_evaluation(
                pinned,
                split="holdout",
                baseline_spec=base_spec,
                candidate_spec=cand_spec,
                runner=native_lean_runner,
                archive_report=True,
            )
            assert hold_report["totals"]["baseline"]["verified_progress"]["exact_progress"] == 2
            assert hold_report["totals"]["candidate"]["verified_progress"]["exact_progress"] == 4
            assert hold_report["totals"]["candidate"]["verified_progress"]["refuted"] == 1
            assert hold_report["totals"]["candidate"]["verified_progress"]["open_expected_matched"] == 1
            assert hold_report["totals"]["candidate"]["timing"]["verification_wait_ms"] > 0
            assert hold_report["totals"]["candidate"]["timing"]["model_latency_ms"] > 0

            with Store() as store:
                # Active route was never touched by evaluation runs.
                assert store.query("human", "SELECT * FROM rm.lean_current_route") == []

                review = {
                    "format_version": 1,
                    "cases": [
                        {
                            "case_key": c["case_key"],
                            "baseline_minutes": "2.0",
                            "candidate_minutes": "1.0",
                            "baseline_invalid_receipts": 0,
                            "candidate_invalid_receipts": 0,
                        }
                        for c in hold_cases
                    ],
                }
                base_binding = {
                    "strategy": "ranked",
                    "profile": None,
                    "configuration_sha256": CFG_SHA,
                    "effective_sha256": EFF_SHA,
                    "search_revision": REV_SHA,
                }
                cand_binding = {
                    "strategy": "ranked",
                    "profile": "BOTTLENECK_V2",
                    "configuration_sha256": CFG_SHA,
                    "effective_sha256": "5" * 64,
                    "search_revision": REV_SHA,
                }

                # 4. Promote via existing attestation + activation, then roll back via existing rollback path.
                promoted = bs.promote_evaluated_route(
                    store,
                    hold_report,
                    review,
                    baseline_binding=base_binding,
                    candidate_binding=cand_binding,
                    actor=ACTOR,
                    reason="Promote evaluated Lean route after native Lean 4.19 holdout.",
                    require_bottleneck_coverage=True,
                    archive_review=True,
                )
                [active] = store.query("human", "SELECT * FROM rm.lean_current_route")
                assert str(active["id"]) == promoted["event_id"]
                assert active["effective"] == cand_binding

                rolled_back = bs.rollback_evaluated_route(
                    store,
                    promoted["event_id"],
                    actor=ACTOR,
                    reason="Verify native Lean rollback restores exact baseline.",
                )
                [restored] = store.query("human", "SELECT * FROM rm.lean_current_route")
                assert str(restored["id"]) == rolled_back["event_id"]
                assert restored["effective"] == base_binding
