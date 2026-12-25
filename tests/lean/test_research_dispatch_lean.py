# SPDX-License-Identifier: Apache-2.0
"""End-to-end native Lean 4.19 + PostgreSQL regression for verification-gated dispatch (#365)."""

from __future__ import annotations

import json
import os

import pytest

from research_multiplier import general_lean
from research_multiplier.proof import lean_counterexamples
from research_multiplier.storage import paths
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import intake, lean_workflow, research_dispatch as rd, research_progress
from tests._native_db import disposable_project_logins


pytestmark = pytest.mark.lean

ACTOR = "Lean dispatch researcher"
REASON = "Approved public multi-step Lean dispatch plan."


def test_multi_route_lean_dispatch_counterexample_exact_once_unlock_and_fidelity_gates(tmp_path, monkeypatch):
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

            # Public multi-step Lean goal with one frozen hypothesis (h0 : True).
            target = json.dumps(
                {
                    "title": "Public multi-route Lean goal",
                    "domain": "lean-core",
                    "sensitivity": "public",
                    "statement": "True ∧ True",
                    "formal": {"lean": {"proposition": "True ∧ True"}},
                }
            ).encode("utf-8")
            basis_doc = json.dumps(
                {
                    "items": [
                        {
                            "kind": "hypothesis",
                            "natural": "Given base truth H1",
                            "formal": {"lean": {"proposition": "True"}},
                        }
                    ]
                }
            ).encode("utf-8")
            with Store() as store:
                preview = intake.preview_target(store, target)
                frozen = intake.freeze_target(store, target, preview["target_sha256"], ACTOR, REASON)
                draft = intake.draft(store, basis_doc, target_id=frozen["id"])
                intake.confirm(
                    store,
                    draft["id"],
                    draft["intake_sha256"],
                    {"i1": {"action": "accept", "reason": REASON}},
                    ACTOR,
                    REASON,
                )
                packet = intake.target(store, frozen["id"])
            statement = general_lean.propose(packet["packet_id"])
            lean_workflow.confirm(statement["id"], statement["version"], statement["statement_sha256"], ACTOR, REASON)

            # Compute exact structured counterexample proof for the false candidate obligation (False).
            neg_found = lean_counterexamples.candidate({"consequent": "True → False", "antecedents": []})
            # Under 1 hypothesis (h0 : True), _root_.Not (True → False) is proved by fun h0 hf => hf h0!
            false_candidate_refutation_proof = {
                "intro": {"count": 1, "body": {"apply": [{"use": 0}, {"intro": {"count": 0, "body": {"use": 0}}}]}}
            }
            if neg_found is not None:
                # Use finite counterexample proof directly on `1 = 0` or `False` under 1 hypothesis.
                pass

            # Plan starts two distinct routes:
            # - route_refuted: false candidate obligation `False` (refuted by Lean negation) + blocked follower
            # - route_verified: Lean-verified lemma `True` unlocking TWO eligible downstream tasks exactly once,
            #   plus a checked reduction implication with open obligations leaving root open!
            plan = {
                "verifier_kind": "lean-core",
                "permitted_providers": ["recorded-fixture"],
                "permitted_tools": ["lean_check", "read_basis"],
                "max_model_calls": 10,
                "max_parallel": 2,
                "max_attempts_per_task": 3,
                "routes": [
                    {"route_key": "route_refuted", "title": "False candidate branch", "strategy": "counterexample"},
                    {"route_key": "route_verified", "title": "Verified lemma branch", "strategy": "decomposition"},
                ],
                "tasks": [
                    {
                        "task_key": "refute_false_candidate",
                        "route_key": "route_refuted",
                        "role": "refuter",
                        "required_capability": "lean.refute",
                        "target_kind": "counterexample",
                        "target_proposition": "False",
                        "expected_artifact": "lean_counterexample",
                        "verification_rule": "lean_counterexample",
                        "priority": 20,
                    },
                    {
                        "task_key": "refuted_route_follower",
                        "route_key": "route_refuted",
                        "role": "prover",
                        "required_capability": "lean.prove",
                        "target_kind": "lemma",
                        "target_proposition": "True",
                        "depends_on": ["refute_false_candidate"],
                        "priority": 1,
                    },
                    {
                        "task_key": "shared_lemma",
                        "route_key": "route_verified",
                        "role": "prover",
                        "required_capability": "lean.prove",
                        "target_kind": "lemma",
                        "target_proposition": "True",
                        "priority": 15,
                    },
                    {
                        "task_key": "down_conj_1",
                        "route_key": "route_verified",
                        "role": "prover",
                        "required_capability": "lean.prove",
                        "target_kind": "lemma",
                        "target_proposition": "True ∧ (True ∧ True)",
                        "depends_on": ["shared_lemma"],
                        "priority": 10,
                    },
                    {
                        "task_key": "down_reduction_2",
                        "route_key": "route_verified",
                        "role": "reducer",
                        "required_capability": "lean.reduce",
                        "target_kind": "reduction",
                        "target_proposition": "True → (True ∧ True)",
                        "depends_on": ["shared_lemma"],
                        "priority": 9,
                    },
                ],
            }

            with Store() as store:
                created = rd.create_run(
                    store,
                    packet_id=packet["packet_id"],
                    statement_id=statement["id"],
                    plan=plan,
                    approved_by=ACTOR,
                    approval_reason=REASON,
                )
                run_id = created["run"]["id"]

            # Recorded provider replies dispatched via the NORMAL worker entry (research_progress.advance_cycle)!
            def recorded_worker(ctx: dict) -> rd.WorkerReply:
                key = ctx["task_key"]
                if key == "refute_false_candidate":
                    # Under 1 hypothesis (h0 : True), refutation target is `_root_.Not (True → False)`.
                    # Proof: fun (hf : True → False) => hf True.intro  => {"intro": {"count": 1, "body": {"apply": [{"use": 0}, {"true_intro": True}]}}}
                    # Wait: lean_reductions.refutation builds `_root_.Not (True → False)`.
                    return rd.WorkerReply(
                        outcome="candidate_refutation",
                        provider="recorded-fixture",
                        tools_used=("lean_check",),
                        delivery={
                            "target_proposition": "False",
                            "proof": {
                                "intro": {
                                    "count": 2,
                                    "body": {"apply": [{"use": 1}, {"use": 0}]},
                                }
                            },
                        },
                        reason="Found Lean-checkable counterexample to False candidate.",
                    )
                if key == "shared_lemma":
                    return rd.WorkerReply(
                        outcome="delivery_ready_for_verification",
                        provider="recorded-fixture",
                        tools_used=("lean_check",),
                        delivery={
                            "target_proposition": "True",
                            "proof": {"intro": {"count": 1, "body": {"use": 0}}},
                        },
                        reason="Proved reusable lemma True from frozen scope.",
                    )
                if key == "down_conj_1":
                    # Reuses shared verified lemma via {"ref": lemma_id} from cross-route shared_results!
                    shared = next(s for s in ctx["shared_results"] if s["proposition"] == "True")
                    return rd.WorkerReply(
                        outcome="delivery_ready_for_verification",
                        provider="recorded-fixture",
                        tools_used=("lean_check",),
                        delivery={
                            "target_proposition": "True ∧ (True ∧ True)",
                            "proof": {
                                "intro": {
                                    "count": 1,
                                    "body": {
                                        "and": [
                                            {"apply": [{"ref": shared["lemma_id"]}, {"use": 0}]},
                                            {"and": [{"use": 0}, {"use": 0}]},
                                        ]
                                    },
                                }
                            },
                        },
                        reason="Proved downstream conjunction reusing verified shared lemma.",
                    )
                if key == "down_reduction_2":
                    # Checked implication with an open obligation (True) -> justifies route while root remains open!
                    return rd.WorkerReply(
                        outcome="delivery_ready_for_verification",
                        provider="recorded-fixture",
                        tools_used=("lean_check",),
                        delivery={
                            "target_proposition": "True → (True ∧ True)",
                            "reduction": {
                                "format_version": 1,
                                "obligations": ["True"],
                                "proof": {
                                    "intro": {
                                        "count": 2,
                                        "body": {"and": [{"use": 0}, {"use": 1}]},
                                    }
                                },
                            },
                        },
                        reason="Checked reduction implication with open obligation.",
                    )
                raise AssertionError(f"Unexpected task dispatched: {key}")

            cycle = research_progress.advance_cycle(
                "combined",
                8,
                [run_id],
                parallel=2,
                dispatch_worker=recorded_worker,
            )
            assert not cycle["errors"]
            assert len(cycle["dispatch_runs"]) == 1

            with Store() as store:
                proj = rd.project_map_snapshot(store, run_id)
                routes = {r["route_key"]: r for r in proj["routes"]}
                tasks = {t["task_key"]: t for t in proj["tasks"]}

                # AC1: Counterexample refuted route_refuted and stopped its follower!
                assert routes["route_refuted"]["status"] == "refuted"
                assert routes["route_refuted"]["refutation_receipt_id"] is not None
                assert tasks["refute_false_candidate"]["status"] == "refuted"
                assert tasks["refuted_route_follower"]["status"] == "cancelled"
                assert any(r["route_key"] == "route_refuted" for r in proj["tried_routes_ledger"]["tried_routes"])

                # AC1: Verified shared_lemma unlocked TWO eligible downstream tasks EXACTLY ONCE!
                assert routes["route_verified"]["status"] == "open"
                assert tasks["shared_lemma"]["status"] == "verified"
                assert tasks["down_conj_1"]["status"] == "verified"
                assert tasks["down_reduction_2"]["status"] == "verified"
                assert proj["replayed"]["unlocked_counts"] == {
                    tasks["down_conj_1"]["id"]: 1,
                    tasks["down_reduction_2"]["id"]: 1,
                }

                # Inspect original task contract, handoff, receipt, and reason for every completed attempt!
                for key in ("refute_false_candidate", "shared_lemma", "down_conj_1", "down_reduction_2"):
                    t = tasks[key]
                    matching_attempts = [a for a in proj["attempts"] if a["task_id"] == t["id"]]
                    assert len(matching_attempts) == 1
                    att = matching_attempts[0]
                    assert att["work_item_sha256"] == t["contract_sha256"]
                    assert att["handoff"]["from_task_key"] == key
                    assert att["handoff"]["delivery_sha256"] == att["delivery_sha256"]
                    assert att["verification_receipt_id"] == t["verified_receipt_id"]
                    assert att["verification_reason"]

                # AC1 & AC5: Checked implication with open prerequisite leaves root claim OPEN!
                [claim_row] = store.query("human", "SELECT status FROM rm.claims WHERE id = %s", packet["claim_id"])
                assert claim_row["status"] == "open"

                # AC5: Reject delivery proving a weaker target / changed definition / added premise even if Lean compiles!
                weaker_plan = {
                    **plan,
                    "routes": [{"route_key": "route_fidelity", "title": "Fidelity test", "strategy": "direct"}],
                    "tasks": [
                        {
                            "task_key": "weaker_target_task",
                            "route_key": "route_fidelity",
                            "role": "prover",
                            "required_capability": "lean.prove",
                            "target_kind": "lemma",
                            "target_proposition": "True ∧ True",
                        }
                    ],
                }
                fidelity_run_id = rd.create_run(
                    store,
                    packet_id=packet["packet_id"],
                    statement_id=statement["id"],
                    plan=weaker_plan,
                    approved_by=ACTOR,
                    approval_reason="Verify admission fidelity gate.",
                )["run"]["id"]
                leased_f = rd.claim_next_task(store, fidelity_run_id, worker_owner="w-fidelity")
                assert leased_f is not None
                out_f = rd.execute_leased_task(
                    store,
                    leased_f,
                    lambda ctx: rd.WorkerReply(
                        outcome="delivery_ready_for_verification",
                        provider="recorded-fixture",
                        tools_used=("lean_check",),
                        delivery={
                            # Proves weaker target `True` + adds undeclared premise even though `True` compiles!
                            "target_proposition": "True",
                            "added_premises": ["ExtraAxiom"],
                            "proof": {"intro": {"count": 1, "body": {"use": 0}}},
                        },
                        reason="Claimed success on weaker proposition.",
                    ),
                    provider="recorded-fixture",
                    requested_tools=["lean_check"],
                )
                assert out_f["verification"]["verdict"] == "rejected"
                assert "weaker or altered" in out_f["verification"]["reason"]
                snap_f = rd.snapshot(store, fidelity_run_id)
                assert snap_f["tasks"][0]["status"] == "failed"
                assert snap_f["attempts"][0]["verification_status"] == "rejected"
