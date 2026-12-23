"""Lean plugin bridge connecting exact reproducible computations to native Lean verification (#78)."""

import importlib
from pathlib import Path
from typing import Any, Callable
from uuid import UUID

from research_multiplier.domain_packages import reproducible_computation as comp
from research_multiplier.storage.postgres import Store
from research_multiplier.workflows import computation_workflow, lean_workflow


def verify_for_lean_claim(
    statement_id: UUID | str,
    archive_path: Path,
    proof_submission: dict[str, Any],
    output_dir: Path,
    *,
    lean: Path | str | None = None,
    expected_bound_check: Callable[[dict[str, Any], dict[str, Any]], bool] | None = None,
    theorems: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Replay an exact computation, verify the corresponding Lean statement under its confirmed basis, and link both."""
    replayed = comp.replay_computation(archive_path, verify_exact=True)
    archive = comp.load_archive(archive_path)
    if archive["evidence_class"] != "exact_certificate":
        raise comp.ComputationError("Only exact_certificate computations can inform a verified Lean claim.")

    with Store() as store:
        statement = lean_workflow._statement(store, "verifier", statement_id)
        if not statement["check_ready"]:
            raise ValueError("Confirm the Lean statement under its basis before bridging computation evidence.")
        if retired := computation_workflow.retired_hashes(store, "verifier", archive):
            raise comp.ComputationError(f"Computation depends on retired verification inputs: {', '.join(retired)}")
        if expected_bound_check is not None and not expected_bound_check(archive, statement):
            raise comp.ComputationError("Checked computation result does not match the confirmed Lean statement.")

    general_lean = importlib.import_module("research_multiplier.general_lean")
    lean_report = general_lean.check(
        statement_id,
        proof_submission,
        Path(output_dir),
        lean=lean,
        theorems=theorems,
    )
    with Store() as store:
        ev_rows = store.query(
            "verifier",
            "SELECT id, claim_id, contract_sha256, lean_check_id, verifier_name, verifier_version, code_revision "
            "FROM rm.evidence_foundation_status WHERE id = %s",
            UUID(lean_report["evidence_id"]),
        )
        if not ev_rows:
            raise ValueError("Verified Lean evidence record was not found.")
        ev = ev_rows[0]
        saved = computation_workflow.insert_record(
            store,
            "verifier",
            claim_id=ev["claim_id"],
            contract_sha256=ev["contract_sha256"],
            archive=archive,
            evidence_id=ev["id"],
            lean_check_id=ev["lean_check_id"],
            verifier_name=ev["verifier_name"],
            verifier_version=ev["verifier_version"],
            checker_revision=ev["code_revision"],
            reproducible=replayed["reproducible"],
            extra={
                "lean_bridge": {
                    "statement_id": str(statement_id),
                    "statement_sha256": statement["statement_sha256"],
                    "checker_result": replayed["checker_result"],
                }
            },
        )
    return {
        "computation_id": saved["id"],
        "evidence_id": lean_report["evidence_id"],
        "lean_check_id": str(ev["lean_check_id"]) if ev["lean_check_id"] else None,
        "reproducible": replayed["reproducible"],
        "lean_report": lean_report,
        "record": saved,
    }
