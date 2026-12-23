# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL regressions for reproducible computation, exact certificates, review, and staleness (#78)."""

import json
import os
from uuid import UUID, uuid4

import pytest

from research_multiplier import production
from research_multiplier.domain_packages import reproducible_computation as comp
from research_multiplier.storage import paths
from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import (
    computation_workflow,
    formalization,
    research_review,
    workbench_results,
)
from tests._native_db import disposable_database, disposable_project_logins, project_logins


pytestmark = pytest.mark.postgres
ACTOR = "Computation fixture"
REASON = "Reviewed the CHSH LP statement and exact witness."


@pytest.fixture
def project_env(tmp_path, monkeypatch):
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
            yield tmp_path, workspace


def _confirm_chsh_claim(target_value: int | str, title: str):
    draft = formalization.draft(comp.chsh_lp_spec(target_value=target_value), title, domain="linear-program")
    formalization.confirm(draft["id"], draft["version"], draft["packet_sha256"], [], ACTOR, REASON)
    assert formalization.show(draft["id"])["proof_ready"] is True
    return draft


def test_migration_0094_to_0095_and_db_invariants():
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0094")
        upgrade(dsn)
        with (
            project_logins(dsn) as logins,
            psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
        ):
            assert human.execute("SELECT to_regprocedure('rm.read_evidence_computation(uuid)') IS NOT NULL").fetchone()[
                0
            ]
            assert human.execute("SELECT rm.read_claim_computations(%s)", (uuid4(),)).fetchone()[0] == []
            assert human.execute("SELECT rm.read_evidence_computation(%s)", (uuid4(),)).fetchone()[0] is None


def test_chsh_exact_proof_refutation_corrupted_rejection_review_and_recheck(project_env):
    tmp_path, workspace = project_env
    runs_dir = workspace / "runs"
    source_dep_sha = "b" * 64

    # 1. Exact matching CHSH bound (= 2): archive -> independent replay -> checker -> review -> approve.
    draft_exact = _confirm_chsh_claim(2, "CHSH classical bound is 2")
    exact_archive_path, exact_archive = comp.run_computation(
        "chsh-rational-lp",
        {"target_value": 2},
        output_dir=tmp_path / "archives" / "chsh-exact",
        parameters={"formulation": "local-polytope"},
        resource_limit={"max_seconds": 10, "max_iterations": 64},
        dependencies=[{"kind": "source", "id": "chsh-spec-v1", "sha256": source_dep_sha}],
    )
    submitted = computation_workflow.submit_exact_computation(
        draft_exact["id"],
        exact_archive_path,
        runs_dir,
    )
    assert submitted["reproducible"] is True
    assert submitted["evidence_class"] == "exact_certificate"
    assert submitted["human_review"] == "pending"
    assert submitted["checker_result"]["objective"] == "2"

    # Separate run directory replay reproduces the exact verification check.
    run_file = runs_dir / str(draft_exact["claim_id"]) / "run.json"
    assert production.replay(run_file) is True

    # Surface result, scope, verifier, and reproducibility in existing review interfaces.
    evidence_id = UUID(submitted["evidence_id"])
    with Store() as store:
        inbox = research_review.inbox(store, claim_id=draft_exact["claim_id"])
        assert [item["item_id"] for item in inbox] == [evidence_id]

        packet = research_review.evidence_packet(store, evidence_id, run_directory=run_file.parent)
        assert packet["computation"]["id"] == submitted["computation_id"]
        assert packet["computation"]["tool_name"] == "chsh-rational-lp"
        assert packet["computation"]["scope_sha256"] == exact_archive["scope_sha256"]
        assert packet["computation"]["verifier_name"] == "exact-linear-program"
        assert packet["computation"]["reproducible"] is True
        assert packet["computation"]["needs_recheck"] is False
        assert packet["verification"]["needs_recheck"] is False
        explained = research_review.explain_evidence(store, evidence_id, run_directory=run_file.parent)
        assert "chsh-rational-lp" in explained

        detail = workbench_results.evidence_detail(store, evidence_id)
        assert detail["computation"]["id"] == submitted["computation_id"]
        assert detail["computation"]["needs_recheck"] is False

    # Reuse existing researcher approval and promotion.
    production.review_evidence(evidence_id, "approve", ACTOR, "Verified CHSH LP witness and bound.")
    with Store() as store:
        approved_packet = research_review.evidence_packet(store, evidence_id, run_directory=run_file.parent)
        assert approved_packet["verification"]["review_status"] == "approved"

    # 2. Numeric observation and bounded search stay strictly separate from exact evidence.
    num_path, _ = comp.run_computation(
        "chsh-numeric-sweep",
        {"label": "chsh-sweep"},
        output_dir=tmp_path / "archives" / "chsh-num",
        parameters={"samples": 24, "tolerance": 1e-6},
        seed=11,
    )
    bounded_path, _ = comp.run_computation(
        "chsh-bounded-search",
        {"label": "chsh-bounded"},
        output_dir=tmp_path / "archives" / "chsh-bounded",
        parameters={"max_assignments": 4},
        seed=3,
    )
    obs_rec = computation_workflow.record_observation(draft_exact["claim_id"], num_path)
    bnd_rec = computation_workflow.record_observation(draft_exact["claim_id"], bounded_path)
    assert obs_rec["evidence_class"] == "numeric_observation" and obs_rec["evidence_id"] is None
    assert obs_rec["record"]["precision"] == {"arithmetic": "float64", "tolerance": 1e-6}
    assert bnd_rec["evidence_class"] == "bounded_search" and bnd_rec["evidence_id"] is None
    assert bnd_rec["record"]["coverage"] == {"domain_size": 16, "checked_count": 4, "complete": False}

    with pytest.raises(comp.ComputationError, match="Only exact_certificate"):
        computation_workflow.submit_exact_computation(draft_exact["id"], num_path, runs_dir)

    # 3. Wrong target (3) refuted under original CHSH assumptions -> counterexample in review -> refuted claim.
    draft_wrong = _confirm_chsh_claim(3, "CHSH classical bound is 3")
    wrong_archive_path, _ = comp.run_computation(
        "chsh-rational-lp",
        {"target_value": 3},
        output_dir=tmp_path / "archives" / "chsh-wrong",
    )

    # Corrupted certificate is rejected before touching PostgreSQL review queue.
    corrupted = json.loads(wrong_archive_path.read_text(encoding="utf-8"))
    corrupted["result"]["witness"]["dual"] = [1]
    corrupted_path = tmp_path / "archives" / "chsh-corrupted.json"
    corrupted_path.write_text(json.dumps(corrupted), encoding="utf-8")
    with pytest.raises(comp.ComputationError, match="integrity digest mismatch"):
        computation_workflow.submit_exact_computation(draft_wrong["id"], corrupted_path, runs_dir)
    with Store() as store:
        assert research_review.inbox(store, claim_id=draft_wrong["claim_id"]) == []

    # Out-of-scope exact archive (target 2 submitted against target 3 claim) is rejected.
    with pytest.raises(comp.ComputationError, match="scope differs"):
        computation_workflow.submit_exact_computation(draft_wrong["id"], exact_archive_path, runs_dir)

    refuted = computation_workflow.submit_exact_computation(draft_wrong["id"], wrong_archive_path, runs_dir)
    assert refuted["checker_result"]["evidence_kind"] == "counterexample"
    refute_ev_id = UUID(refuted["evidence_id"])
    with Store() as store:
        refute_packet = research_review.evidence_packet(store, refute_ev_id)
        assert refute_packet["refutation"]["mode"] == "exact_certificate"
        assert refute_packet["computation"]["evidence_class"] == "exact_certificate"
    production.review_evidence(refute_ev_id, "approve", ACTOR, "Confirmed exact CHSH refutation of target 3.")
    production.promote_evidence(refute_ev_id, "Refute false CHSH target 3.")
    with Store() as store:
        assert store.frozen(draft_wrong["claim_id"])["status"] == "refuted"

    # 4. Withdrawing/retiring a computation input marks downstream evidence as needing recheck.
    with Store() as store:
        store.query(
            "human",
            "SELECT rm.retire_verification_input('source', %s, %s)",
            source_dep_sha,
            "Source dataset version withdrawn for recheck.",
        )
        stale_packet = research_review.evidence_packet(store, evidence_id, run_directory=run_file.parent)
        assert stale_packet["computation"]["needs_recheck"] is True
        assert "input_retired" in stale_packet["computation"]["stale_reasons"]
        assert stale_packet["verification"]["needs_recheck"] is True
        stale_detail = workbench_results.evidence_detail(store, evidence_id)
        assert stale_detail["computation"]["needs_recheck"] is True
        assert stale_detail["receipt"]["needs_recheck"] is True

        # Listing computations for the claim surfaces all 3 (exact, numeric, bounded) with distinct classes.
        claim_comps = computation_workflow.list_claim_computations(store, draft_exact["claim_id"])
        assert {item["evidence_class"] for item in claim_comps} == {
            "exact_certificate",
            "numeric_observation",
            "bounded_search",
        }
