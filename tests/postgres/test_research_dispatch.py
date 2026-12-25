# SPDX-License-Identifier: Apache-2.0
"""Disposable PostgreSQL 18 tests for verification-gated research task dispatch (#365)."""

from __future__ import annotations

import json
import os
from threading import Barrier
import time
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import intake, research_dispatch as rd, workbench_sections
from tests._native_db import disposable_database, disposable_project_logins


pytestmark = pytest.mark.postgres

ACTOR = "Dispatch researcher"
REASON = "Approved synthetic multi-route dispatch test."


class _FixtureVerifier:
    """Deterministic domain verifier for testing PostgreSQL dispatch mechanics without Lean latency."""

    def verify(self, store, snapshot, task, attempt, delivery, *, lean=None, mathlib_project=None, output=None):
        retired = {
            row["id"]
            for row in store.query("verifier", "SELECT version_id::text AS id FROM rm.formal_item_retirements")
        }
        err = rd.check_delivery_fidelity(snapshot["run"], task, delivery, retired_basis_ids=retired)
        if err is not None:
            return rd.VerificationVerdict(verdict="rejected", reason=err, retryable=False)

        receipt_id = str(uuid4())
        receipt_sha = rd.canonical_sha256({"task": task["id"], "delivery": delivery, "receipt_id": receipt_id})
        used_basis = tuple(delivery.get("basis_version_ids") or snapshot["run"].get("basis_version_ids") or ())
        if attempt.get("outcome") == "candidate_refutation":
            return rd.VerificationVerdict(
                verdict="refuted",
                reason="Checked counterexample refuted route candidate.",
                receipt_id=receipt_id,
                receipt_sha256=receipt_sha,
                used_basis_ids=used_basis,
            )
        return rd.VerificationVerdict(
            verdict="admitted",
            reason=f"Verified {task['task_key']}.",
            receipt_id=receipt_id,
            receipt_sha256=receipt_sha,
            lemma_id=str(uuid4()),
            used_basis_ids=used_basis,
            summary=f"Admitted {task['target_proposition']}",
        )


def _freeze_claim_with_premise(store: Store, *, title: str = "Dispatch claim"):
    body = json.dumps(
        {
            "title": title,
            "domain": "lean-core",
            "sensitivity": "public",
            "statement": f"{title}: True ∧ True",
            "formal": {"lean": {"proposition": "True ∧ True"}},
        }
    ).encode("utf-8")
    preview = intake.preview_target(store, body)
    frozen = intake.freeze_target(store, body, preview["target_sha256"], ACTOR, REASON)
    basis_doc = json.dumps(
        {
            "items": [
                {
                    "kind": "hypothesis",
                    "natural": "Baseline trusted premise P1",
                    "formal": {"lean": {"proposition": "True"}},
                }
            ]
        }
    ).encode("utf-8")
    draft = intake.draft(store, basis_doc, target_id=frozen["id"])
    intake.confirm(
        store,
        draft["id"],
        draft["intake_sha256"],
        {"i1": {"action": "accept", "reason": REASON}},
        ACTOR,
        REASON,
    )
    return intake.target(store, frozen["id"])


def test_migration_0099_to_0100_and_prereq_lease_recovery_concurrency_recheck_and_blockers(tmp_path, monkeypatch):
    import psycopg

    # 1. Verify 0099 -> 0100 upgrade cleanly creates all dispatch tables.
    with disposable_database() as dsn:
        upgrade(dsn, "0099")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.dispatch_runs')").fetchone() == (None,)
        upgrade(dsn)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (migration_head(),)
            for rel in (
                "rm.dispatch_runs",
                "rm.dispatch_routes",
                "rm.dispatch_tasks",
                "rm.dispatch_attempts",
                "rm.dispatch_shared_results",
                "rm.dispatch_blockers",
                "rm.dispatch_events",
            ):
                assert conn.execute(f"SELECT to_regclass('{rel}') IS NOT NULL").fetchone() == (True,)

    verifier = _FixtureVerifier()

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

            with Store() as store:
                packet = _freeze_claim_with_premise(store, title="Multi-route dispatch test")
                plan = {
                    "verifier_kind": "lean-core",
                    "permitted_providers": ["recorded-fixture"],
                    "permitted_tools": ["read_basis", "lean_check"],
                    "max_model_calls": 12,
                    "max_parallel": 2,
                    "max_attempts_per_task": 3,
                    "routes": [
                        {"route_key": "route_a", "title": "Primary route", "strategy": "direct"},
                        {"route_key": "route_b", "title": "Independent helper route", "strategy": "helper"},
                    ],
                    "tasks": [
                        {
                            "task_key": "a_needs_prereq",
                            "route_key": "route_a",
                            "role": "prover",
                            "required_capability": "lean.prove",
                            "target_kind": "lemma",
                            "target_proposition": "Goal_A",
                            "priority": 10,
                        },
                        {
                            "task_key": "b_proves_prereq",
                            "route_key": "route_b",
                            "role": "prover",
                            "required_capability": "lean.prove",
                            "target_kind": "lemma",
                            "target_proposition": "Prereq_X",
                            "priority": 5,
                        },
                        {
                            "task_key": "b_parallel_1",
                            "route_key": "route_b",
                            "role": "prover",
                            "required_capability": "lean.prove",
                            "target_kind": "lemma",
                            "target_proposition": "Downstream_1",
                            "depends_on": ["b_proves_prereq"],
                            "priority": 4,
                        },
                        {
                            "task_key": "b_parallel_2",
                            "route_key": "route_b",
                            "role": "prover",
                            "required_capability": "lean.prove",
                            "target_kind": "lemma",
                            "target_proposition": "Downstream_2",
                            "depends_on": ["b_proves_prereq"],
                            "priority": 3,
                        },
                    ],
                }
                created = rd.create_run(
                    store,
                    packet_id=packet["packet_id"],
                    plan=plan,
                    approved_by=ACTOR,
                    approval_reason=REASON,
                )
                run_id = created["run"]["id"]
                assert len(created["run"]["basis_version_ids"]) >= 1

                # --- AC4: Out-of-scope provider rejected BEFORE dispatch with zero budget consumed ---
                leased_bad = rd.claim_next_task(store, run_id, worker_owner="w-bad", route_key="route_a")
                assert leased_bad is not None
                with pytest.raises(rd.DispatchScopeError, match="Provider"):
                    rd.execute_leased_task(
                        store,
                        leased_bad,
                        lambda ctx: rd.WorkerReply(outcome="delivery_ready_for_verification", provider="rogue"),
                        provider="rogue-provider",
                        requested_tools=["read_basis"],
                        verifier=verifier,
                    )
                # Verify zero budget reserved for out-of-scope rejection!
                snap_bad = rd.snapshot(store, run_id)
                assert snap_bad["budget_used"] == 0

                # Create a clean run for AC2 + AC3 + AC4 + AC5 + AC6 end-to-end verification.
                created2 = rd.create_run(
                    store,
                    packet_id=packet["packet_id"],
                    plan=plan,
                    approved_by=ACTOR,
                    approval_reason="Clean run for full lifecycle.",
                )
                run2 = created2["run"]["id"]

                # --- AC2a: Pre-dispatch expired lease is requeued under retry policy ---
                leased_exp = rd.claim_next_task(
                    store, run2, worker_owner="w-crashed-early", lease_seconds=1, route_key="route_a"
                )
                assert leased_exp is not None
                time.sleep(1.15)
                assert rd.expire_leases(store, run2) == 1
                snap_after_exp = rd.snapshot(store, run2)
                a_task = next(t for t in snap_after_exp["tasks"] if t["task_key"] == "a_needs_prereq")
                assert a_task["status"] == "queued"
                assert snap_after_exp["budget_used"] == 0  # Pre-dispatch expiry released budget reservation!

                # --- AC2b: Stalled attempt with missing_prerequisite; independent work continues! ---
                leased_a = rd.claim_next_task(store, run2, worker_owner="w-a1", route_key="route_a")
                assert leased_a is not None
                rd.execute_leased_task(
                    store,
                    leased_a,
                    lambda ctx: rd.WorkerReply(
                        outcome="missing_prerequisite",
                        provider="recorded-fixture",
                        tools_used=("read_basis",),
                        missing_prerequisite="Prereq_X",
                        reason="Need Prereq_X verified first.",
                    ),
                    provider="recorded-fixture",
                    requested_tools=["read_basis"],
                    verifier=verifier,
                )
                snap_blocked = rd.snapshot(store, run2)
                a_task = next(t for t in snap_blocked["tasks"] if t["task_key"] == "a_needs_prereq")
                assert a_task["status"] == "blocked_prerequisite"
                # Cannot lease a_needs_prereq yet!
                assert rd.claim_next_task(store, run2, worker_owner="w-check", route_key="route_a") is None

                # Independent work on route_b continues and verifies Prereq_X!
                leased_b = rd.claim_next_task(store, run2, worker_owner="w-b1", route_key="route_b")
                assert leased_b is not None and leased_b["task"]["task_key"] == "b_proves_prereq"

                # First simulate a recoverable_runtime_failure (released lease) before retry succeeds!
                rd.execute_leased_task(
                    store,
                    leased_b,
                    lambda ctx: rd.WorkerReply(
                        outcome="recoverable_runtime_failure",
                        provider="recorded-fixture",
                        tools_used=("read_basis",),
                        reason="Transient timeout; retry cleanly.",
                    ),
                    provider="recorded-fixture",
                    requested_tools=["read_basis"],
                    verifier=verifier,
                )
                leased_b_retry = rd.claim_next_task(store, run2, worker_owner="w-b2", route_key="route_b")
                assert leased_b_retry is not None and leased_b_retry["attempt"]["generation"] == 2

                # --- AC3a: Restart around completion recovers delivery & budget without duplication ---
                delivery_b = {"target_proposition": "Prereq_X", "proof": {"ok": True}}
                rd.mark_attempt_dispatched(
                    store,
                    leased_b_retry["attempt"]["id"],
                    worker_owner="w-b2",
                    provider="recorded-fixture",
                    model_id="fixture",
                    tools_used=["read_basis"],
                )
                first_rec = rd.record_attempt_outcome(
                    store,
                    leased_b_retry["attempt"]["id"],
                    worker_owner="w-b2",
                    outcome="delivery_ready_for_verification",
                    reason="Produced Prereq_X",
                    delivery=delivery_b,
                )
                assert first_rec["replayed"] is False
                # Simulate restart immediately replaying the exact completion!
                replay_rec = rd.record_attempt_outcome(
                    store,
                    leased_b_retry["attempt"]["id"],
                    worker_owner="w-b2",
                    outcome="delivery_ready_for_verification",
                    reason="Produced Prereq_X",
                    delivery=delivery_b,
                )
                assert replay_rec["replayed"] is True

                # Verify b_proves_prereq -> unlocks BOTH b_parallel_1 & b_parallel_2 AND unblocks a_needs_prereq!
                ver_b = rd.verify_attempt(store, run2, leased_b_retry["attempt"]["id"], verifier=verifier)
                assert ver_b["verdict"] == "admitted"
                assert len(ver_b["unlocked_task_ids"]) == 2
                assert len(ver_b["unblocked_task_ids"]) == 1
                # Replaying verification produces zero duplicate unlocks!
                ver_b_replay = rd.verify_attempt(store, run2, leased_b_retry["attempt"]["id"], verifier=verifier)
                assert ver_b_replay["replayed"] is True
                assert ver_b_replay["unlocked_task_ids"] == []

                # --- AC3b: Concurrent dispatch across 2 real PostgreSQL workers (SKIP LOCKED) ---
                barrier = Barrier(2)
                seen_keys: list[str] = []

                def concurrent_worker(ctx):
                    if ctx["task_key"] in {"a_needs_prereq", "b_parallel_1"}:
                        barrier.wait(timeout=10)
                    seen_keys.append(ctx["task_key"])
                    return rd.WorkerReply(
                        outcome="delivery_ready_for_verification",
                        provider="recorded-fixture",
                        tools_used=("read_basis",),
                        delivery={"target_proposition": ctx["work_item"]["target_proposition"], "ok": True},
                        reason="Concurrent delivery.",
                    )

                stepped = rd.step_run(
                    run2,
                    concurrent_worker,
                    parallel=2,
                    max_tasks=6,
                    provider="recorded-fixture",
                    requested_tools=["read_basis"],
                    verifier=verifier,
                )
                assert not stepped["errors"]
                assert sorted(seen_keys) == ["a_needs_prereq", "b_parallel_1", "b_parallel_2"]
                assert all(t["status"] == "verified" for t in stepped["snapshot"]["tasks"])

                # --- AC3c: Provider call with unknown outcome retains reservation & surfaces blocker ---
                unknown_plan = {
                    **plan,
                    "tasks": [
                        {
                            "task_key": "u_task",
                            "route_key": "route_a",
                            "role": "prover",
                            "required_capability": "lean.prove",
                            "target_kind": "lemma",
                            "target_proposition": "Unknown_Target",
                        },
                        {
                            "task_key": "indep_task",
                            "route_key": "route_b",
                            "role": "prover",
                            "required_capability": "lean.prove",
                            "target_kind": "lemma",
                            "target_proposition": "Independent_Target",
                        },
                    ],
                }
                run3 = rd.create_run(
                    store,
                    packet_id=packet["packet_id"],
                    plan=unknown_plan,
                    approved_by=ACTOR,
                    approval_reason="Unknown outcome and coalesced blocker check.",
                )["run"]["id"]
                leased_u = rd.claim_next_task(
                    store, run3, worker_owner="w-crash-mid-call", lease_seconds=1, route_key="route_a"
                )
                assert leased_u is not None
                rd.mark_attempt_dispatched(
                    store,
                    leased_u["attempt"]["id"],
                    worker_owner="w-crash-mid-call",
                    provider="recorded-fixture",
                    model_id="fixture",
                    tools_used=["read_basis"],
                )
                time.sleep(1.15)
                assert rd.expire_leases(store, run3) == 1
                snap_u = rd.snapshot(store, run3)
                assert snap_u["budget_used"] == 1  # Reservation RETAINED!
                u_task = next(t for t in snap_u["tasks"] if t["task_key"] == "u_task")
                assert u_task["status"] == "unknown_outcome"

                # --- AC6: Repeat blocker coalesces into ONE inbox item; replay matches; independent route continues ---
                blk_id = snap_u["blockers"][0]["id"]
                rd.open_blocker(
                    store,
                    run3,
                    blocker_key=f"unknown_outcome:{u_task['id']}",
                    kind="unknown_outcome_recovery",
                    goal_summary="Multi-route dispatch test",
                    reason="Repeat alert while unresolved.",
                    affected_task_ids=[u_task["id"]],
                    available_actions=["reconcile_retry", "reconcile_cancel"],
                )
                rd.open_blocker(
                    store,
                    run3,
                    blocker_key=f"unknown_outcome:{u_task['id']}",
                    kind="unknown_outcome_recovery",
                    goal_summary="Multi-route dispatch test",
                    reason="Third alert while unresolved.",
                    affected_task_ids=[u_task["id"]],
                    available_actions=["reconcile_retry", "reconcile_cancel"],
                )
                inbox = workbench_sections.inbox(store)
                dispatch_inbox = [item for item in inbox["items"] if item["kind"] == "resolve_dispatch_blocker"]
                assert len(dispatch_inbox) == 1
                assert str(dispatch_inbox[0]["item_id"]) == blk_id
                assert dispatch_inbox[0]["detail"]["repeat_count"] == 3

                # Independent route_b STILL runs while route_a has an open researcher blocker!
                leased_indep = rd.claim_next_task(store, run3, worker_owner="w-indep", route_key="route_b")
                assert leased_indep is not None and leased_indep["task"]["task_key"] == "indep_task"

                # Deterministic event replay reproduces exact visible decision and counts!
                proj3 = rd.project_map_snapshot(store, run3)
                assert proj3["replayed"]["open_blocker_count"] == 1
                assert proj3["replayed"]["open_blockers"][0]["id"] == blk_id
                assert proj3["replayed"]["open_blockers"][0]["repeat_count"] == 3

                # Policy-based recovery resolves blocker and requeues u_task!
                resolved = rd.resolve_blocker(
                    store, blk_id, action="reconcile_retry", actor=ACTOR, reason="Confirmed no provider reply."
                )
                assert resolved["status"] == "resolved"
                assert (
                    next(t for t in rd.snapshot(store, run3)["tasks"] if t["task_key"] == "u_task")["status"]
                    == "queued"
                )

                # --- AC4 & AC5: Retracting dependency & withdrawing a used premise marks affected work needs_recheck ---
                snap2_before = rd.snapshot(store, run2)
                shared_prereq = next(s for s in snap2_before["shared_results"] if s["proposition"] == "Prereq_X")
                retract_report = rd.retract_shared_result(store, shared_prereq["id"], reason="Found gap in premise.")
                assert (
                    len(retract_report["affected_task_ids"]) >= 3
                )  # Prereq_X + transitive b_parallel_1 & b_parallel_2!

                # History stays intact while stale reuse is blocked!
                snap2_retracted = rd.snapshot(store, run2)
                assert len(snap2_retracted["attempts"]) == len(snap2_before["attempts"])
                assert all(
                    t["status"] == "needs_recheck"
                    for t in snap2_retracted["tasks"]
                    if t["task_key"] in {"b_proves_prereq", "b_parallel_1", "b_parallel_2"}
                )

                # Now withdraw the actual frozen basis premise via rm.retire_formal_item!
                basis_id = snap2_before["run"]["basis_version_ids"][0]
                store.query("human", "SELECT rm.retire_formal_item(%s, %s)", basis_id, "Premise P1 withdrawn.")
                recheck_report = rd.recheck_basis(store, run2)
                assert basis_id in recheck_report["retired_basis_ids"]
                snap2_final = rd.snapshot(store, run2)
                assert all(t["status"] == "needs_recheck" for t in snap2_final["tasks"])
                assert all(s["retracted"] for s in snap2_final["shared_results"])
                # Pausing and attempting to resume while basis is withdrawn is rejected!
                rd.pause_run(store, run2, actor=ACTOR, reason="Hold during premise review.")
                with pytest.raises(Exception):
                    rd.resume_run(store, run2, actor=ACTOR, reason="Attempt resume with retired basis.")
