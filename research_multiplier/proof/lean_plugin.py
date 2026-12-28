# SPDX-License-Identifier: Apache-2.0
"""Lean-core implementation of the A3 VerificationPlugin capability interface."""

from __future__ import annotations

from typing import Any

from research_multiplier.protocol.verification_plugins import VerificationPlugin


def _setup_sources():
    from research_multiplier.proof.packaged_lean import SETUP_SOURCES

    return SETUP_SOURCES


def _source_digest(raw: bytes) -> str:
    from research_multiplier.proof.lean_runner import digest

    return digest(raw)


def _prepare_environment(source, project):
    from research_multiplier.proof.packaged_lean import prepare

    return prepare(source, project)


def _validate_statement_syntax(document) -> None:
    from research_multiplier.proof.lean_statement_syntax import require_supported

    require_supported(document)


def _parse_parameters(formal):
    from research_multiplier.lean_parameters import parameters

    return parameters(formal)


def _read_statement(store, role, statement_id):
    from research_multiplier.workflows import lean_workflow

    return lean_workflow._statement(store, role, statement_id)


def _extract_target(frozen):
    from research_multiplier import general_lean

    return general_lean._target(frozen)


def _conjunction_obligations(target, premise_count):
    from research_multiplier.proof import lean_proof_search

    return lean_proof_search.conjunction(target, premise_count)


def _claim_budgeted_job(store, owner, seconds, job_id, *, retry=False, policy_id=None):
    from research_multiplier.policy.lean_budget import claim

    return claim(store, owner, seconds, job_id, retry=retry, policy_id=policy_id)


def _pending_passes(store, limit, scope, *, public_model_policies=False):
    from research_multiplier.storage.lean_progress import pending_lean_passes

    return pending_lean_passes(store, limit, scope, public_model_policies=public_model_policies)


def _hold_pass(store, item):
    from research_multiplier.storage.lean_progress import hold_lean_pass

    return hold_lean_pass(store, item)


def _select_search_strategy(store, *, needs_model=False):
    from research_multiplier.evaluations import lean_evolution

    return lean_evolution.selection(store, needs_model=needs_model)


def _run_search(*args, **kwargs):
    from research_multiplier.workflows.lean_search import search

    return search(*args, **kwargs)


def _derive_lemma_plan(statement_id, plan, *, retry=True):
    from research_multiplier.workflows import lean_verification

    return lean_verification.derive_plan(statement_id, plan, retry=retry)


def _screen_conjecture(formal, basis_items):
    from research_multiplier.proof import lean_counterexamples, lean_statement_syntax

    lean_body = formal.get("lean") if isinstance(formal, dict) else None
    proposition = lean_body.get("proposition") if isinstance(lean_body, dict) else None
    if not isinstance(proposition, str) or not proposition.strip():
        return {
            "kind": "syntax_and_finite_screen",
            "status": "unsupported_formal_shape",
            "summary": "Expected formal.lean.proposition for Lean Core screening.",
        }
    antecedents = [
        item["formal"]["lean"]["proposition"]
        for item in basis_items
        if isinstance(item, dict)
        and item.get("kind") == "hypothesis"
        and isinstance((item.get("formal") or {}).get("lean"), dict)
        and isinstance(item["formal"]["lean"].get("proposition"), str)
    ]
    scope = {"consequent": proposition, "antecedents": antecedents}
    try:
        lean_statement_syntax.require_supported({"formal": formal})
    except ValueError as exc:
        return {
            "kind": "syntax_and_finite_screen",
            "status": "syntax_error",
            "error": str(exc)[:300],
            "summary": "Formalization draft failed Lean Core syntax screening.",
        }
    found = lean_counterexamples.candidate(scope)
    if found is not None:
        return {
            "kind": "finite_counterexample",
            "status": "counterexample_found",
            "witness": found["witness"],
            "summary": "Low-cost finite screening found a counterexample candidate.",
        }
    boolean = lean_counterexamples.boolean_proof(scope)
    if boolean is not None:
        return {
            "kind": "finite_boolean_check",
            "status": "supported_finite",
            "assignments_checked": boolean["assignments_checked"],
            "summary": "Passed finite boolean truth-table screening with no counterexample.",
        }
    return {
        "kind": "syntax_and_finite_screen",
        "status": "no_counterexample_found",
        "summary": "Proposition syntax validated; no low-cost finite counterexample found.",
    }


def _verify_dispatch_delivery(
    store,
    snapshot,
    task,
    attempt,
    delivery,
    *,
    fidelity_check,
    canonical_sha256,
    lean=None,
    mathlib_project=None,
    output=None,
):
    from importlib import import_module
    import json
    import re

    from research_multiplier.storage import paths
    from research_multiplier.storage.artifacts import Artifacts
    from research_multiplier.storage.postgres import DatabaseOperationError

    final_lean_local = import_module("research_multiplier.final_lean_local")
    local_lemma_kernel = import_module("research_multiplier.local_lemma_kernel")
    local_lemmas = import_module("research_multiplier.local_lemmas")
    lean_reductions = import_module("research_multiplier.proof.lean_reductions")
    lean_workflow = import_module("research_multiplier.workflows.lean_workflow")

    run = snapshot["run"]
    statement_id = run.get("statement_id")
    if not statement_id:
        return {
            "verdict": "rejected",
            "reason": "Lean verification requires a confirmed Lean statement bound to the dispatch run.",
        }

    statement = lean_workflow._statement(store, "verifier", statement_id)
    if not statement["check_ready"] or statement["statement_sha256"] != run.get("statement_sha256"):
        return {
            "verdict": "rejected",
            "reason": "Frozen Lean statement changed or is no longer check-ready.",
        }

    retired_rows = store.query("verifier", "SELECT version_id::text AS id FROM rm.formal_item_retirements")
    retired_ids = {row["id"] for row in retired_rows}
    trusted_sha = (statement["body"].get("trusted_source") or {}).get("sha256")
    fidelity_error = fidelity_check(
        run,
        task,
        delivery,
        expected_trusted_source_sha256=trusted_sha,
        retired_basis_ids=retired_ids,
    )
    if fidelity_error is not None:
        return {"verdict": "rejected", "reason": fidelity_error, "retryable": False}

    retracted_lemmas = {s["lemma_id"] for s in snapshot["shared_results"] if s["retracted"] and s.get("lemma_id")}
    proof_payload = delivery.get("proof")
    if isinstance(proof_payload, dict) and retracted_lemmas:
        serialized = json.dumps(proof_payload, sort_keys=True)
        for bad_lemma in sorted(retracted_lemmas):
            if bad_lemma in serialized:
                return {
                    "verdict": "rejected",
                    "reason": f"Rejected stale reuse of retracted dependency lemma {bad_lemma}.",
                    "retryable": False,
                }

    frozen = store.frozen(run["claim_id"])
    if frozen is None:
        return {"verdict": "rejected", "reason": "Frozen claim contract is unavailable.", "retryable": False}

    artifacts = Artifacts(paths.object_store(), workspace=False)
    subject = {"claim_id": str(statement["claim_id"]), "contract_sha256": frozen["contract_sha256"]}
    contract = artifacts.put(frozen["contract_bytes"], raw=True)
    known = {str(row["id"]): row for row in local_lemmas._rows(store, statement["id"])}
    checked_runtime = local_lemma_kernel.verify_environment(statement, lean=lean, mathlib_project=mathlib_project)
    used_basis = tuple(
        dict.fromkeys(str(x) for x in (delivery.get("basis_version_ids") or run.get("basis_version_ids") or []))
    )

    if attempt.get("outcome") == "candidate_refutation" or task["target_kind"] == "counterexample":
        neg_proof = delivery.get("proof")
        if not isinstance(neg_proof, dict):
            return {
                "verdict": "rejected",
                "reason": "Counterexample refutation requires a structured Lean proof of the obligation negation.",
            }
        negated_prop = lean_reductions.refutation(statement, task["target_proposition"])
        node = {"name": "DispatchRouteCounterexample", "proposition": negated_prop, "proof": neg_proof}
        try:
            lemma = local_lemmas._derive(
                store,
                artifacts,
                statement,
                subject,
                contract,
                known,
                node,
                {},
                checked_runtime=checked_runtime,
                retry=True,
            )
        except (ValueError, OSError) as error:
            if isinstance(error, DatabaseOperationError) and error.retryable:
                raise
            return {
                "verdict": "rejected",
                "reason": f"Lean rejected counterexample refutation: {str(error)[:500]}",
                "retryable": False,
            }
        receipt_id = str(lemma["verification_attempt_id"])
        return {
            "verdict": "refuted",
            "reason": f"Independently Lean-checked counterexample refuted {task['target_proposition']!r}.",
            "receipt_id": receipt_id,
            "receipt_sha256": canonical_sha256(
                {
                    "kind": "lean_route_refutation",
                    "statement_sha256": statement["statement_sha256"],
                    "proposition": task["target_proposition"],
                    "lemma_id": str(lemma["id"]),
                    "verification_attempt_id": receipt_id,
                }
            ),
            "lemma_id": str(lemma["id"]),
            "used_basis_ids": used_basis,
            "summary": f"Refuted candidate on route {task['route_key']}: {task['target_proposition']}",
        }

    if task["target_kind"] == "reduction":
        reduction_doc = delivery.get("reduction")
        if not isinstance(reduction_doc, dict):
            return {
                "verdict": "rejected",
                "reason": "Reduction delivery must include a version-1 reduction document with obligations and proof.",
            }
        try:
            implication = lean_reductions.register_checked(
                store,
                artifacts,
                statement,
                subject,
                contract,
                known,
                reduction_doc,
                checked_runtime=checked_runtime,
                retry=True,
            )
        except (ValueError, OSError) as error:
            if isinstance(error, DatabaseOperationError) and error.retryable:
                raise
            return {
                "verdict": "rejected",
                "reason": f"Lean rejected reduction implication: {str(error)[:500]}",
                "retryable": False,
            }
        receipt_id = str(implication["verification_attempt_id"])
        return {
            "verdict": "admitted",
            "reason": "Checked reduction implication admitted; root claim remains open until obligations verify.",
            "receipt_id": receipt_id,
            "receipt_sha256": canonical_sha256(
                {
                    "kind": "lean_reduction",
                    "statement_sha256": statement["statement_sha256"],
                    "implication_id": str(implication["id"]),
                    "obligations": reduction_doc.get("obligations", []),
                    "verification_attempt_id": receipt_id,
                }
            ),
            "lemma_id": str(implication["id"]),
            "used_basis_ids": used_basis,
            "summary": f"Checked reduction implication ({len(reduction_doc.get('obligations', []))} obligations).",
        }

    if task["target_kind"] == "goal":
        proof = delivery.get("proof")
        if not isinstance(proof, dict):
            return {
                "verdict": "rejected",
                "reason": "Goal delivery must supply a structured Lean proof for the frozen goal.",
            }
        try:
            goal_report = final_lean_local.check(
                statement["id"],
                {"format_version": 1, "proof": proof},
                output or paths.runs() / "lean",
                lean,
                retry=True,
                mathlib_project=mathlib_project,
                checked_runtime=checked_runtime,
            )
        except (ValueError, OSError) as error:
            if isinstance(error, DatabaseOperationError) and error.retryable:
                raise
            return {
                "verdict": "rejected",
                "reason": f"Lean rejected root goal proof: {str(error)[:500]}",
                "retryable": False,
            }
        receipt_id = str(goal_report["evidence_id"])
        return {
            "verdict": "admitted",
            "reason": "Lean kernel verified exact frozen goal; awaiting researcher review before adoption.",
            "receipt_id": receipt_id,
            "receipt_sha256": canonical_sha256(
                {
                    "kind": "lean_goal_evidence",
                    "statement_sha256": statement["statement_sha256"],
                    "evidence_id": receipt_id,
                    "attempt_id": str(goal_report["attempt_id"]),
                }
            ),
            "used_basis_ids": used_basis,
            "summary": "Verified exact frozen goal evidence.",
        }

    proof = delivery.get("proof")
    if not isinstance(proof, dict):
        return {"verdict": "rejected", "reason": "Lemma delivery must include a structured Lean proof."}
    node_name = re.sub(r"[^A-Za-z0-9_]", "_", f"Dispatch_{task['task_key']}")[:48]
    node = {"name": node_name, "proposition": task["target_proposition"], "proof": proof}
    try:
        lemma = local_lemmas._derive(
            store,
            artifacts,
            statement,
            subject,
            contract,
            known,
            node,
            {},
            checked_runtime=checked_runtime,
            retry=True,
        )
    except (ValueError, OSError) as error:
        if isinstance(error, DatabaseOperationError) and error.retryable:
            raise
        return {
            "verdict": "rejected",
            "reason": f"Lean rejected lemma candidate: {str(error)[:500]}",
            "retryable": False,
        }

    receipt_id = str(lemma["verification_attempt_id"])
    return {
        "verdict": "admitted",
        "reason": f"Lean kernel verified lemma {task['target_proposition']!r}.",
        "receipt_id": receipt_id,
        "receipt_sha256": canonical_sha256(
            {
                "kind": "lean_local_lemma",
                "statement_sha256": statement["statement_sha256"],
                "proposition": task["target_proposition"],
                "lemma_id": str(lemma["id"]),
                "verification_attempt_id": receipt_id,
            }
        ),
        "lemma_id": str(lemma["id"]),
        "used_basis_ids": used_basis,
        "summary": f"Verified lemma ({task['task_key']}): {task['target_proposition']}",
    }


def _verify_remote_input(
    input_scope: dict[str, Any],
    *,
    input_sha256: str,
    lean_bin: str | None = None,
    timeout_seconds: int = 30,
) -> dict[str, Any]:
    """Verify an assigned immutable Lean input scope with the native Lean compiler and return a receipt."""
    import hashlib
    import json
    from pathlib import Path
    import re
    import shutil
    import subprocess
    from tempfile import TemporaryDirectory

    exe = lean_bin or shutil.which("lean")
    if not exe:
        raise RuntimeError("Native Lean executable is unavailable on this runtime.")

    ver_proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=15, check=False)
    if ver_proc.returncode != 0:
        raise RuntimeError(f"Failed to query Lean version: {ver_proc.stderr.strip()}")
    version_line = (ver_proc.stdout.strip().splitlines() or ["unknown"])[0]
    match = re.search(r"version\s+([0-9]+\.[0-9]+\.[0-9]+)", version_line)
    lean_version = match.group(1) if match else version_line

    # Materialize immutable Lean source from either approved source_files (.lean) or inline lean_code.
    lean_text: str | None = None
    entry_name = "RemoteTask.lean"
    source_files = input_scope.get("source_files")
    if isinstance(source_files, list):
        for item in source_files:
            if (
                isinstance(item, dict)
                and str(item.get("path", "")).endswith(".lean")
                and isinstance(item.get("text"), str)
            ):
                lean_text = item["text"]
                entry_name = Path(str(item["path"])).name
                break
    if lean_text is None and isinstance(input_scope.get("lean_code"), str):
        lean_text = input_scope["lean_code"]
    if not lean_text or not lean_text.strip():
        raise ValueError("Remote Lean input scope contains no verifiable Lean source.")

    # Reject escape hatches (`sorry` / `admit` / `axiom`) so remote receipts represent genuine kernel checks.
    if re.search(r"\b(sorry|admit|axiom)\b", lean_text):
        verified = False
        stdout = ""
        stderr = "Rejected forbidden escape hatch (sorry/admit/axiom) in Lean input."
        exit_code = 1
    else:
        with TemporaryDirectory(prefix="trellin-remote-lean-") as tmp_dir:
            target = Path(tmp_dir) / entry_name
            target.write_text(lean_text, encoding="utf-8")
            proc = subprocess.run(
                [exe, str(target)],
                cwd=tmp_dir,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                check=False,
            )
            exit_code = proc.returncode
            stdout = proc.stdout.strip()
            stderr = proc.stderr.strip()
            verified = exit_code == 0

    output_doc = {
        "domain": "lean-core",
        "entry": entry_name,
        "input_sha256": input_sha256,
        "lean_version": lean_version,
        "verified": verified,
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
    }
    output_bytes = json.dumps(output_doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    output_sha256 = hashlib.sha256(output_bytes).hexdigest()
    receipt = {
        **output_doc,
        "output_sha256": output_sha256,
        "receipt_sha256": hashlib.sha256(
            json.dumps(
                {
                    "domain": "lean-core",
                    "input_sha256": input_sha256,
                    "output_sha256": output_sha256,
                    "lean_version": lean_version,
                    "verified": verified,
                },
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
    }
    return {
        "filename": f"{Path(entry_name).stem}-receipt.json",
        "media_type": "application/json",
        "output_bytes": output_bytes,
        "output_sha256": output_sha256,
        "receipt": receipt,
        "verified": verified,
    }


def build_plugin() -> VerificationPlugin:
    from research_multiplier import general_lean
    from research_multiplier.storage.lean_progress import ACTIVE_LEAN_POLICY_SQL

    return VerificationPlugin(
        domain="lean-core",
        theorem_name=general_lean.THEOREM,
        active_policy_sql=ACTIVE_LEAN_POLICY_SQL,
        setup_sources=_setup_sources,
        source_digest=_source_digest,
        prepare_environment=_prepare_environment,
        validate_statement_syntax=_validate_statement_syntax,
        parse_parameters=_parse_parameters,
        read_statement=_read_statement,
        extract_target=_extract_target,
        conjunction_obligations=_conjunction_obligations,
        claim_budgeted_job=_claim_budgeted_job,
        pending_passes=_pending_passes,
        hold_pass=_hold_pass,
        select_search_strategy=_select_search_strategy,
        run_search=_run_search,
        derive_lemma_plan=_derive_lemma_plan,
        screen_conjecture=_screen_conjecture,
        verify_dispatch_delivery=_verify_dispatch_delivery,
        verify_remote_input=_verify_remote_input,
    )
