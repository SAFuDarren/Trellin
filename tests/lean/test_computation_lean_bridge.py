# SPDX-License-Identifier: Apache-2.0
"""Native Lean 4 + PostgreSQL regression: exact CHSH computation informing a verified Lean claim (#78)."""

import json
import os
from uuid import UUID

import pytest

from research_multiplier import general_lean
from research_multiplier.domain_packages import reproducible_computation as comp
from research_multiplier.proof import lean_computation
from research_multiplier.storage import paths
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import (
    intake,
    lean_workflow,
    research_review,
    workbench_results,
)
from tests._native_db import disposable_project_logins


pytestmark = pytest.mark.lean
ACTOR = "Computation Lean fixture"
REASON = "Reviewed the CHSH classical bound Lean statement under its confirmed basis."

CHSH_LEAN_BOUND_2 = (
    "(∀ a0 a1 b0 b1 : Fin 2, "
    "(2 * Int.ofNat a0.val - 1) * (2 * Int.ofNat b0.val - 1) "
    "+ (2 * Int.ofNat a0.val - 1) * (2 * Int.ofNat b1.val - 1) "
    "+ (2 * Int.ofNat a1.val - 1) * (2 * Int.ofNat b0.val - 1) "
    "- (2 * Int.ofNat a1.val - 1) * (2 * Int.ofNat b1.val - 1) "
    "≤ (2 : Int)) "
    "∧ ((1 : Int) * 1 + 1 * 1 + 1 * 1 - 1 * 1 = (2 : Int))"
)


def test_chsh_computation_informs_and_verifies_native_lean_claim(tmp_path, monkeypatch):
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

            # 1. Run exact CHSH rational LP computation and archive it with an explicit source dependency.
            dep_sha = "c" * 64
            archive_path, archive = comp.run_computation(
                "chsh-rational-lp",
                {"target_value": 2},
                output_dir=tmp_path / "chsh-computation",
                dependencies=[{"kind": "source", "id": "chsh-basis", "sha256": dep_sha}],
            )
            assert archive["result"]["claimed_value"] == "2"

            # 2. Freeze and confirm the corresponding Lean Core claim under its confirmed basis.
            target = json.dumps(
                {
                    "title": "CHSH classical bound (Lean Core)",
                    "domain": "lean-core",
                    "sensitivity": "public",
                    "statement": CHSH_LEAN_BOUND_2,
                    "formal": {"lean": {"proposition": CHSH_LEAN_BOUND_2}},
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

            # 3. Replay computation and verify the Lean claim through the native Lean verifier.
            proof = {"format_version": 1, "proof": {"and": [{"decide": True}, {"decide": True}]}}
            bridged = lean_computation.verify_for_lean_claim(
                statement["id"],
                archive_path,
                proof,
                workspace / "lean-out",
                expected_bound_check=lambda rec, stmt: (
                    f"≤ ({rec['result']['claimed_value']} : Int)" in stmt["body"]["theorem_type"]
                ),
            )
            assert bridged["reproducible"] is True
            assert bridged["lean_report"]["accepted"] is True
            assert bridged["lean_check_id"] is not None

            evidence_id = UUID(bridged["evidence_id"])
            with Store() as store:
                review_packet = research_review.evidence_packet(store, evidence_id)
                assert review_packet["computation"]["id"] == bridged["computation_id"]
                assert review_packet["computation"]["lean_check_id"] == bridged["lean_check_id"]
                assert review_packet["computation"]["reproducible"] is True
                assert review_packet["computation"]["needs_recheck"] is False
                detail = workbench_results.evidence_detail(store, evidence_id)
                assert detail["computation"]["lean_check_id"] == bridged["lean_check_id"]

                # 4. Retiring the computation input flags downstream Lean evidence as needing recheck
                #    and prevents reusing the retired archive for a new Lean bridge.
                store.query(
                    "human",
                    "SELECT rm.retire_verification_input('source', %s, %s)",
                    dep_sha,
                    "Retired CHSH source basis.",
                )
                stale = research_review.evidence_packet(store, evidence_id)
                assert stale["computation"]["needs_recheck"] is True
                assert "input_retired" in stale["computation"]["stale_reasons"]
                assert stale["verification"]["needs_recheck"] is True

            with pytest.raises(comp.ComputationError, match="retired verification inputs"):
                lean_computation.verify_for_lean_claim(
                    statement["id"],
                    archive_path,
                    proof,
                    workspace / "lean-out-retired",
                )
