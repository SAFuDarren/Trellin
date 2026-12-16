# SPDX-License-Identifier: Apache-2.0
"""Lean-core implementation of the A3 VerificationPlugin capability interface."""

from __future__ import annotations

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
    )
