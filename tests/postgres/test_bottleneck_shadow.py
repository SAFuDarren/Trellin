# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL 18 tests for bottleneck shadow evaluation intake, review, holdout promotion, and rollback (#80)."""

from __future__ import annotations

import json
import os
from uuid import uuid4

import pytest

from research_multiplier.domain_packages import reproducible_computation as comp
from research_multiplier.evaluations import bottleneck_shadow as bs
from research_multiplier.storage import paths
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import computation_workflow, intake
from tests._native_db import disposable_database, disposable_project_logins


pytestmark = pytest.mark.postgres
ACTOR = "Shadow eval researcher"
REASON = "Reviewed bottleneck scope, evidence versions, and holdout results."

START_SHA = "1" * 64
CFG_SHA = "2" * 64
EFF_SHA = "3" * 64
REV_SHA = "4" * 64
REC_SHA = "5" * 64
ALT_SHA = "6" * 64


def _freeze_claim(store: Store, *, title: str, sensitivity: str = "public", statement: str | None = None) -> dict:
    body = json.dumps(
        {
            "title": title,
            "domain": "lean-core",
            "sensitivity": sensitivity,
            "statement": statement or f"{title}: forall n : Nat, n = n",
            "formal": {"lean": {"proposition": "∀ n : Nat, n = n"}},
        }
    ).encode("utf-8")
    preview = intake.preview_target(store, body)
    frozen = intake.freeze_target(store, body, preview["target_sha256"], ACTOR, REASON)
    draft = intake.draft(store, b'{"items":[]}', target_id=frozen["id"])
    intake.confirm(store, draft["id"], draft["intake_sha256"], {}, ACTOR, REASON)
    return intake.target(store, frozen["id"])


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
            "provider": "fixture",
            "model_id": "fixture-model",
            "family": "fixture",
            "capabilities": {"structured_output": True},
            "configuration_sha256": CFG_SHA,
        },
        "coordination": {"cross_claim_reuse": False},
    }


def _route_binding(*, strategy: str = "ranked", profile: str | None = None, effective_sha: str = EFF_SHA) -> dict:
    return {
        "strategy": strategy,
        "profile": profile,
        "configuration_sha256": CFG_SHA,
        "effective_sha256": effective_sha,
        "search_revision": REV_SHA,
    }


def test_migration_0095_to_0096_and_db_invariants(tmp_path, monkeypatch):
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0095")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.bottleneck_eval_cases')").fetchone() == (None,)
        upgrade(dsn)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (migration_head(),)
            assert conn.execute("SELECT to_regclass('rm.bottleneck_eval_cases') IS NOT NULL").fetchone() == (True,)
            assert conn.execute("SELECT to_regclass('rm.bottleneck_eval_case_reviews') IS NOT NULL").fetchone() == (
                True,
            )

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
                # Restricted claim cannot be captured or approved as public.
                restricted_claim = _freeze_claim(store, title="Private local bottleneck", sensitivity="restricted")
                with pytest.raises(ValueError, match="restricted"):
                    bs.capture_from_claim(
                        store,
                        restricted_claim["claim_id"],
                        case_key="restricted-leak",
                        category="costly_dead_end",
                        case_kind="unresolved",
                        expected_outcome="open",
                        split="development",
                        sensitivity="public",
                        actor=ACTOR,
                    )
                local_case = bs.capture_from_claim(
                    store,
                    restricted_claim["claim_id"],
                    case_key="restricted-local",
                    category="costly_dead_end",
                    case_kind="unresolved",
                    expected_outcome="open",
                    split="development",
                    actor=ACTOR,
                )
                assert local_case["sensitivity"] == "restricted"
                assert local_case["review_status"] == "pending_review"

                # Verifier cannot review/approve a bottleneck case (human-only).
                with pytest.raises(Exception):
                    store.query(
                        "verifier",
                        "SELECT rm.review_bottleneck_case(%s, 'approved', 'restricted', %s, %s)",
                        local_case["id"],
                        ACTOR,
                        REASON,
                    )
                # Human cannot approve a restricted case as public.
                with pytest.raises(Exception):
                    bs.review_case(
                        store,
                        local_case["id"],
                        decision="approved",
                        approved_sensitivity="public",
                        actor=ACTOR,
                        reason=REASON,
                    )
                approved_local = bs.review_case(
                    store,
                    local_case["id"],
                    decision="approved",
                    approved_sensitivity="restricted",
                    actor=ACTOR,
                    reason="Keep restricted local-only.",
                )
                assert approved_local["review_status"] == "approved"
                assert approved_local["approved_sensitivity"] == "restricted"

                # Split disjointness enforced at DB level.
                dep_sha = "a" * 64
                dev_ext = bs.capture_external_case(
                    store,
                    case_key="split-dev",
                    category="missed_reuse",
                    case_kind="proof",
                    expected_outcome="verified",
                    split="development",
                    sensitivity="public",
                    starting_scope={"fixture": "same-scope"},
                    evidence_versions=[{"kind": "source", "id": "src-1", "sha256": dep_sha}],
                    bottleneck_summary={"missed_lemmas": 1},
                    actor=ACTOR,
                )
                with pytest.raises(Exception):
                    bs.capture_external_case(
                        store,
                        case_key="split-hold-dup",
                        category="missed_reuse",
                        case_kind="proof",
                        expected_outcome="verified",
                        split="holdout",
                        sensitivity="public",
                        starting_scope={"fixture": "same-scope"},
                        evidence_versions=[{"kind": "source", "id": "src-1", "sha256": dep_sha}],
                        bottleneck_summary={"missed_lemmas": 1},
                        actor=ACTOR,
                    )

                # Retiring an input flags the dependent bottleneck case as needs_recheck.
                store.query(
                    "human",
                    "SELECT rm.retire_verification_input('source', %s, %s)",
                    dep_sha,
                    "Retired bottleneck source fixture.",
                )
                listed = {c["case_key"]: c for c in bs.list_cases(store)}
                assert listed[dev_ext["case_key"]]["needs_recheck"] is True
                assert "source_retired" in listed[dev_ext["case_key"]]["stale_reasons"]


def test_end_to_end_bottleneck_review_paired_holdout_promotion_and_rollback(tmp_path, monkeypatch):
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
                # 1. Record a real claim with a #78 exact CHSH computation artifact attached.
                claim = _freeze_claim(store, title="CHSH repeated bottleneck claim", sensitivity="public")
                archive_path, archive = comp.run_computation(
                    "chsh-rational-lp",
                    {"target_value": 2},
                    output_dir=workspace / "chsh-bottleneck",
                )
                frozen_row = store.frozen(claim["claim_id"])
                assert frozen_row is not None
                comp_row = computation_workflow.insert_record(
                    store,
                    "verifier",
                    claim_id=claim["claim_id"],
                    contract_sha256=frozen_row["contract_sha256"],
                    archive=archive,
                )

                # 2. Capture recorded bottleneck from the claim + external paired cases for dev and holdout.
                captured = [
                    bs.capture_from_claim(
                        store,
                        claim["claim_id"],
                        case_key="dev-chsh-claim",
                        category="repeated_attempts",
                        case_kind="computation_assisted",
                        expected_outcome="verified",
                        split="development",
                        actor=ACTOR,
                        note="Repeated unguided proof attempts before attaching CHSH exact LP certificate.",
                    ),
                    bs.capture_external_case(
                        store,
                        case_key="dev-decomp-ext",
                        category="upstream_decomposition_failure",
                        case_kind="multi_route",
                        expected_outcome="verified",
                        split="development",
                        sensitivity="public",
                        starting_scope={"fixture": "dev-decomp-ext", "routes": 2},
                        evidence_versions=[{"kind": "source", "id": "dev-decomp", "sha256": REC_SHA}],
                        bottleneck_summary={"invalid_reductions": 2},
                        actor=ACTOR,
                    ),
                    bs.capture_external_case(
                        store,
                        case_key="hold-decomp-ext",
                        category="upstream_decomposition_failure",
                        case_kind="multi_route",
                        expected_outcome="verified",
                        split="holdout",
                        sensitivity="public",
                        starting_scope={"fixture": "hold-decomp-ext", "routes": 2},
                        evidence_versions=[{"kind": "source", "id": "hold-decomp", "sha256": REC_SHA}],
                        bottleneck_summary={"invalid_reductions": 2},
                        actor=ACTOR,
                    ),
                    bs.capture_external_case(
                        store,
                        case_key="hold-reuse-ext",
                        category="missed_reuse",
                        case_kind="proof",
                        expected_outcome="verified",
                        split="holdout",
                        sensitivity="public",
                        starting_scope={"fixture": "hold-reuse-ext"},
                        evidence_versions=[{"kind": "source", "id": "hold-reuse", "sha256": ALT_SHA}],
                        bottleneck_summary={"missed_reuse_attempts": 3},
                        actor=ACTOR,
                    ),
                    bs.capture_external_case(
                        store,
                        case_key="hold-refute-ext",
                        category="invalid_reduction",
                        case_kind="refutation",
                        expected_outcome="refuted",
                        split="holdout",
                        sensitivity="public",
                        starting_scope={"fixture": "hold-refute-ext"},
                        evidence_versions=[{"kind": "source", "id": "hold-refute", "sha256": REC_SHA}],
                        bottleneck_summary={"bad_reduction_dead_end": True},
                        actor=ACTOR,
                    ),
                    bs.capture_external_case(
                        store,
                        case_key="hold-open-ext",
                        category="costly_dead_end",
                        case_kind="unresolved",
                        expected_outcome="open",
                        split="holdout",
                        sensitivity="public",
                        starting_scope={"fixture": "hold-open-ext"},
                        evidence_versions=[{"kind": "source", "id": "hold-open", "sha256": ALT_SHA}],
                        bottleneck_summary={"wasted_calls": 4},
                        actor=ACTOR,
                    ),
                ]
                assert comp_row["id"] in captured[0]["source_record"]["bottleneck"]["computation_ids"]
                assert all(c["review_status"] == "pending_review" for c in captured)

                # 3. Researcher reviews and approves each case explicitly.
                for item in captured:
                    reviewed = bs.review_case(
                        store,
                        item["id"],
                        decision="approved",
                        approved_sensitivity="public",
                        actor=ACTOR,
                        reason=REASON,
                    )
                    assert reviewed["review_status"] == "approved"

                dev_cases = bs.list_cases(store, split="development", review_status="approved")
                holdout_cases = bs.list_cases(store, split="holdout", review_status="approved")
                pinned = bs.pin_evaluation_sets(dev_cases, holdout_cases, workspace_policy="public")

                base_spec = _spec(name="baseline-legacy", strategy="legacy")
                cand_spec = _spec(name="candidate-ranked", strategy="ranked")
                assert store.query("human", "SELECT * FROM rm.lean_current_route") == []

                def runner(case, side, spec):
                    key = case["case_key"]
                    if key == "dev-chsh-claim":
                        obs = bs.run_computation_assisted_check(
                            "chsh-rational-lp",
                            {"target_value": 2},
                            output_dir=workspace / f"eval-{key}-{side}-{uuid4().hex[:6]}",
                        )
                        obs["model_calls"] = 1 if side == "candidate" else 2
                        obs["model_latency_ms"] = 15.0 if side == "candidate" else 30.0
                        obs["elapsed_ms"] = round(obs["model_latency_ms"] + obs["verification_wait_ms"], 3)
                        return obs
                    if case["expected_outcome"] == "open":
                        return {
                            "outcome": "no_result",
                            "verified_by_checker": False,
                            "search_status": "budget_exhausted",
                            "failure_code": "search_exhausted",
                            "model_calls": 1,
                            "model_latency_ms": 20.0,
                            "verification_wait_ms": 5.0,
                            "elapsed_ms": 25.0,
                        }
                    if case["expected_outcome"] == "refuted":
                        return {
                            "outcome": "refuted",
                            "verified_by_checker": True,
                            "search_status": "awaiting_evidence_review",
                            "receipts": [{"kind": "counterexample", "sha256": REC_SHA, "review_status": "pending"}],
                            "model_calls": 1,
                            "input_tokens": 110,
                            "output_tokens": 35,
                            "cost_usd": "0.0011",
                            "model_latency_ms": 18.0,
                            "verification_wait_ms": 11.0,
                            "elapsed_ms": 29.0,
                        }
                    # Upstream decomposition & missed reuse fail on legacy baseline and succeed on ranked candidate.
                    if side == "baseline":
                        return {
                            "outcome": "no_result",
                            "verified_by_checker": False,
                            "search_status": "proof_search_blocked",
                            "failure_code": "decomposition_failed" if "decomp" in key else "missed_reuse",
                            "model_calls": 2,
                            "input_tokens": 300,
                            "output_tokens": 90,
                            "cost_usd": "0.0030",
                            "model_latency_ms": 55.0,
                            "verification_wait_ms": 18.0,
                            "elapsed_ms": 73.0,
                            "pending_decisions": 1,
                        }
                    return {
                        "outcome": "verified",
                        "verified_by_checker": True,
                        "search_status": "awaiting_evidence_review",
                        "receipts": [{"kind": "lean", "sha256": ALT_SHA, "review_status": "pending"}],
                        "model_calls": 1,
                        "input_tokens": 120,
                        "output_tokens": 40,
                        "cost_usd": "0.0012",
                        "model_latency_ms": 22.0,
                        "verification_wait_ms": 14.0,
                        "elapsed_ms": 36.0,
                        "pending_decisions": 0,
                    }

                # 4. Run paired comparison on development split — active route stays untouched.
                dev_report = bs.run_paired_evaluation(
                    pinned,
                    split="development",
                    baseline_spec=base_spec,
                    candidate_spec=cand_spec,
                    runner=runner,
                    archive_report=True,
                )
                assert dev_report["totals"]["candidate"]["verified_progress"]["exact_progress"] == 2
                assert store.query("human", "SELECT * FROM rm.lean_current_route") == []

                # 5. Run paired comparison on sealed holdout — still leaves active route untouched.
                hold_report = bs.run_paired_evaluation(
                    pinned,
                    split="holdout",
                    baseline_spec=base_spec,
                    candidate_spec=cand_spec,
                    runner=runner,
                    archive_report=True,
                )
                assert bs.status(hold_report["report"]["sha256"])["kind"] == bs.KIND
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
                        for c in holdout_cases
                    ],
                }
                base_binding = _route_binding(strategy="ranked", profile=None, effective_sha=EFF_SHA)
                cand_binding = _route_binding(strategy="ranked", profile="BOTTLENECK_V2", effective_sha=ALT_SHA)

                # Development report cannot promote.
                with pytest.raises(ValueError, match="holdout"):
                    bs.promote_evaluated_route(
                        store,
                        dev_report,
                        review,
                        baseline_binding=base_binding,
                        candidate_binding=cand_binding,
                        actor=ACTOR,
                        reason=REASON,
                    )

                # 6. Promote via existing verifier attestation + human activation path.
                promoted = bs.promote_evaluated_route(
                    store,
                    hold_report,
                    review,
                    baseline_binding=base_binding,
                    candidate_binding=cand_binding,
                    actor=ACTOR,
                    reason="Promote ranked coordination after reviewed holdout improvement.",
                    require_bottleneck_coverage=True,
                    archive_review=True,
                )
                [active] = store.query("human", "SELECT * FROM rm.lean_current_route")
                assert str(active["id"]) == promoted["event_id"]
                assert active["action"] == "activate"
                assert active["effective"] == cand_binding

                # 7. Roll back via existing human rollback path and confirm exact baseline restoration.
                rolled_back = bs.rollback_evaluated_route(
                    store,
                    promoted["event_id"],
                    actor=ACTOR,
                    reason="Exercise rollback to exact baseline strategy.",
                )
                [restored] = store.query("human", "SELECT * FROM rm.lean_current_route")
                assert str(restored["id"]) == rolled_back["event_id"]
                assert restored["action"] == "rollback"
                assert restored["effective"] == base_binding
