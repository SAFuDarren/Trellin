# SPDX-License-Identifier: Apache-2.0
"""Deterministic replay, reduction seeding, refutation, and finite-decision steps for Lean search."""

from research_multiplier import general_lean, local_lemmas, native_reuse
from ..final_lean_local import ReceiptCommitError, check
from ..policy import lean_budget
from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.postgres import DatabaseOperationError
from ..proof import lean_decomposition, lean_proof_search, lean_reductions, lean_search_session, lean_working_reuse
from ..proof.lean_blueprint import _under_scope
from .lean_search_model import (
    MAX_AUTOMATIC_REPLAYS,
    MAX_COUNTEREXAMPLE_OBLIGATIONS,
    MAX_PROPOSED_REDUCTIONS,
    _known_lemmas,
    _link_trace,
    _obligation_key,
    _open_routes,
    _record,
    _supplied_proof,
)


def _review_full(store):
    return store.query("scheduler", "SELECT rm.research_review_capacity() AS remaining")[0]["remaining"] == 0


def _try_native(statement_id, context, *, lean, mathlib_project, output, retry, continue_work):
    target = " ".join(context["consequent"].split())
    matching = []
    for theorem in context["approved_theorems"]:
        if theorem.get("application") != "native":
            continue
        proposition = " ".join(theorem["proposition"].split())
        if proposition in target:
            matching.append((proposition != target, theorem["id"]))
    attempts = []
    for _, identifier in sorted(matching)[:MAX_AUTOMATIC_REPLAYS]:
        if continue_work is not None and not continue_work():
            return {"status": "stopped"}, attempts
        try:
            report = native_reuse.reuse(statement_id, identifier, lean=lean, mathlib_project=mathlib_project,
                                        output=output, retry=retry)
        except (OSError, ValueError) as error:
            if isinstance(error, DatabaseOperationError) and error.retryable:
                raise
            attempts.append({"theorem_version_id": identifier, "status": "replay_unavailable",
                             "reason": str(error)[:1500]})
        else:
            if report.get("accepted") or report["status"] == "lake_scope_review_required":
                return report, attempts
            attempts.append({"theorem_version_id": identifier, "status": "proof_search_blocked",
                             "reason": report.get("block_reason"), "obligations": report.get("missing", [])})
    return {}, attempts


def _seed_reductions(store, artifacts, statement, frozen, context, routes, *,
                     lean, mathlib_project, retry, continue_work, checked_runtime):
    from ..composed_lean import NativeCompositionBlocked, select_runtime

    pending = {obligation["proposition"]
               for route in routes if route["status"] == "awaiting_obligations"
               for obligation in route["obligations"] if not obligation["lemma_id"]}
    candidates = [item for item in context["approved_theorems"]
                  if item.get("application") == "native" and item["proposition"] in pending]
    if not candidates:
        return [], checked_runtime
    selected = checked_runtime or select_runtime(store, statement, lean=lean, mathlib_project=mathlib_project)
    known = _known_lemmas(store, statement["id"])
    subject = {"claim_id": str(statement["claim_id"]), "contract_sha256": frozen["contract_sha256"]}
    contract = artifacts.put(frozen["contract_bytes"], raw=True)
    results = []
    for item in candidates[:MAX_AUTOMATIC_REPLAYS]:
        if continue_work is not None and not continue_work():
            break
        if item["proposition"] not in pending:
            continue
        proof = _under_scope({"ref": item["id"]}, len(context.get("parameters", ())) + len(context["antecedents"]))
        node = {"name": "NativeObligation", "proposition": item["proposition"], "proof": proof}
        result = {"theorem_version_id": item["id"], "proposition": item["proposition"]}
        try:
            row = local_lemmas._derive(store, artifacts, statement, subject, contract, known, node, {},
                                       checked_runtime=selected, retry=retry)
        except NativeCompositionBlocked as error:
            if error.kind == "lake_scope_review_required":
                raise
            result.update(status="proof_search_blocked", obligations=error.details)
        except (OSError, ValueError) as error:
            if isinstance(error, DatabaseOperationError) and error.retryable:
                raise
            result.update(status="replay_unavailable", reason=str(error)[:1500])
        else:
            pending.remove(item["proposition"])
            identifier = str(row["id"])
            known[identifier] = row
            result.update(status="lemma_verified", lemma_id=identifier)
        results.append(result)
    return results, selected


def _route_states(store, statement, *, known=None, attempts=()):
    routes = lean_reductions.statuses(store, statement)
    if any(route["status"] == "awaiting_obligations" for route in routes):
        if known is None:
            known = _known_lemmas(store, statement["id"])
        routes = lean_reductions.with_refutations(routes, statement, known)
    failed = {(row["implication_id"], tuple(row["obligation_lemma_ids"]))
              for row in attempts if row["status"] == "closure_rejected"}
    return [{**route, "status": "closure_rejected"}
            if route["status"] == "ready" and (
                route["implication_id"], tuple(item["lemma_id"] for item in route["obligations"])) in failed
            else route for route in routes]


def _model_usage(store, attempt):
    rows = store.query("verifier", "SELECT execution_ms FROM rm.research_task_status WHERE attempt_id = %s",
                       attempt["id"])
    model = attempt["return"].get("model", {})
    values = {
        "execution_ms": rows[0]["execution_ms"] if rows else None,
        "cached_input_tokens": model.get("parameters", {}).get("cached_input_tokens"),
        **{key: model.get(key) for key in ("input_tokens", "output_tokens", "cost_usd")},
    }
    return {key: value for key, value in values.items() if value is not None}


def _program_progress(store, artifacts, statement, frozen, subject, contract, context, *, checked_runtime, lean,
                      mathlib_project, output, retry, continue_work, on_goal=None, skip=(), history=(), sustained=False,
                      route_attempts=None, checked_candidates=None, planned=None):
    """Check bounded proof candidates for existing obligations and the original goal."""
    from ..composed_lean import NativeCompositionBlocked, select_runtime

    work = []
    attempted = checked_candidates if checked_candidates is not None else set()

    def record_goal(receipt_store, report, reduction_id=None):
        if on_goal is not None:
            on_goal(receipt_store, report, reduction_id, work)

    def candidate(proposition):
        proof = lean_proof_search.candidate(proposition, context, known)
        if proof is None and sustained:
            proof = lean_proof_search.telescope_candidate(
                proposition, context, known, require_quantified_fact=proposition not in telescope_obligations,
            )
        return proof

    known = _known_lemmas(store, statement["id"])
    routes = _route_states(store, statement, known=known) if sustained else lean_reductions.statuses(store, statement)
    goal = context["consequent"]
    premise_count = len(context.get("parameters", ())) + len(context["antecedents"])
    conjunction = lean_decomposition.conjunction(goal, premise_count) if sustained else None
    disjunctions = lean_decomposition.disjunction(goal, premise_count) if sustained else ()
    proposed = [(route, "telescope_disjunction") for route in disjunctions]
    if conjunction is not None:
        proposed.append((conjunction, "telescope_conjunction"))
    elif not routes and not proposed:
        basic = lean_proof_search.conjunction(goal, premise_count)
        if basic is not None:
            proposed.append((basic, "structural_conjunction"))
    telescope_obligations = {item for route, method in proposed if method.startswith("telescope_")
                             for item in route["obligations"]}
    existing = {_obligation_key((item["proposition"] for item in saved["obligations"]), ranked=sustained)
                for saved in routes if saved["status"] != "needs_recheck"}
    if proposed and lean_proof_search.candidate(goal, context, known) is None:
        for route, method in proposed:
            if continue_work is not None and not continue_work():
                break
            shape = _obligation_key(route["obligations"], ranked=sustained)
            if shape in existing:
                continue
            checked_runtime = checked_runtime or select_runtime(store, statement, lean=lean,
                                                               mathlib_project=mathlib_project)
            try:
                implication = lean_reductions.register_checked(
                    store, artifacts, statement, subject, contract, known, route,
                    checked_runtime=checked_runtime, retry=retry,
                )
            except NativeCompositionBlocked:
                raise
            except (ValueError, OSError) as error:
                if isinstance(error, (ReceiptCommitError, DatabaseOperationError)):
                    raise
                checked_runtime.assert_current()
            else:
                known[str(implication["id"])] = implication
                existing.add(shape)
                work.append({"status": "route_checked", "reduction_id": str(implication["id"]),
                             "obligations": route["obligations"], "method": method})
    if work:
        routes = _route_states(store, statement, known=known) if sustained else lean_reductions.statuses(store, statement)
    if sustained:
        routes = lean_search_session.ordered_routes(history, routes)
        replays, checked_runtime = lean_working_reuse.seed(
            store, artifacts, statement, frozen, context, routes, checked_runtime=checked_runtime,
            lean=lean, mathlib_project=mathlib_project, continue_work=continue_work, retry=retry,
        )
        work.extend(replays)
        if any(attempt["status"] == "lemma_verified" for attempt in replays):
            known = _known_lemmas(store, statement["id"])
            routes = lean_search_session.ordered_routes(history, _route_states(store, statement, known=known))
    pending = dict.fromkeys(item["proposition"] for route in _open_routes(routes)
                            for item in route["obligations"] if not item["lemma_id"])
    # The displayed routes and each route's obligations already have explicit size bounds.
    # Finish all their available deterministic checks before consuming a model reservation.
    while pending:
        if continue_work is not None and not continue_work():
            return {}, checked_runtime, work
        supplied = False
        for proposition in pending:
            if proposition in skip:
                continue
            proof = candidate(proposition)
            if proof is None:
                continue
            identity = (proposition, fingerprint(proof))
            if identity not in attempted:
                break
        else:
            choice = _supplied_proof(pending, known, planned, attempted)
            if choice is None:
                break
            proposition, proof, identity = choice
            supplied = True
        attempted.add(identity)
        selected = checked_runtime or select_runtime(store, statement, lean=lean, mathlib_project=mathlib_project)
        checked_runtime = selected
        detail = {"proposition": proposition}
        if supplied:
            detail["source"] = "model_proposal"
        try:
            lemma = local_lemmas._derive(
                store, artifacts, statement, subject, contract, known,
                {"name": "ModelObligation" if supplied else "ProgramObligation", "proposition": proposition,
                 "proof": proof}, {}, checked_runtime=selected, retry=retry,
                on_receipt=planned[2] if supplied and planned is not None else None,
            )
        except NativeCompositionBlocked as error:
            if error.kind == "lake_scope_review_required":
                raise
            detail.update(status="proof_search_blocked", obligations=error.details)
        except (ValueError, OSError) as error:
            if isinstance(error, ReceiptCommitError) or isinstance(error, DatabaseOperationError) and error.retryable:
                raise
            selected.assert_current()
            detail.update(status="candidate_rejected", reason=str(error)[:500])
        else:
            pending.pop(proposition)
            identifier = str(lemma["id"])
            known[identifier] = lemma
            detail.update(status="lemma_verified", lemma_id=identifier)
        work.append(detail)

    if continue_work is not None and not continue_work():
        return {}, checked_runtime, work
    if work:
        routes = _route_states(store, statement, known=known) if sustained else lean_reductions.statuses(store, statement)
        if sustained:
            routes = lean_search_session.ordered_routes(history, routes)
    if any(route["status"] in {"ready", "goal_checked"} for route in routes):
        checked_runtime = checked_runtime or select_runtime(
            store, statement, lean=lean, mathlib_project=mathlib_project
        )
        ready = lean_reductions.close_ready(store, statement, routes=routes, lean=lean, mathlib_project=mathlib_project,
                                           output=output, retry=retry, checked_runtime=checked_runtime,
                                           on_receipt=record_goal if on_goal else None, reuse_current=True,
                                           attempts=route_attempts, continue_work=continue_work)
        if ready:
            return ready, checked_runtime, work

    proof = candidate(goal)
    identity = (goal, fingerprint(proof)) if proof is not None else None
    if proof is None or identity in attempted:
        if sustained:
            refuted, checked_runtime = _refute_obligations(
                store, artifacts, statement, subject, contract, context, routes, known,
                checked_runtime=checked_runtime, lean=lean, mathlib_project=mathlib_project,
                retry=retry, continue_work=continue_work, previous=route_attempts,
            )
            work.extend(refuted)
        return {}, checked_runtime, work
    attempted.add(identity)
    checked_runtime = checked_runtime or select_runtime(store, statement, lean=lean, mathlib_project=mathlib_project)
    try:
        goal = check(statement["id"], {"format_version": 1, "proof": proof}, output, lean,
                     retry=retry, mathlib_project=mathlib_project, checked_runtime=checked_runtime,
                     on_receipt=record_goal if on_goal else None)
    except ReceiptCommitError:
        raise
    except NativeCompositionBlocked as error:
        if error.kind == "lake_scope_review_required":
            raise
        exercise = {"proposition": context["consequent"], "status": "proof_search_blocked",
                    "obligations": error.details}
        return {}, checked_runtime, [*work, exercise]
    except (ValueError, OSError) as error:
        if isinstance(error, DatabaseOperationError) and error.retryable:
            raise
        checked_runtime.assert_current()
        detail = {"proposition": context["consequent"], "status": "candidate_rejected", "reason": str(error)[:500]}
        return {}, checked_runtime, [*work, detail]
    return goal, checked_runtime, work


def _refute_obligations(store, artifacts, statement, subject, contract, context, routes, known, *,
                        checked_runtime, lean, mathlib_project, retry, continue_work, previous):
    """Check finite negatives of individual obligations without closing the research goal."""
    from ..proof import lean_counterexamples
    from ..composed_lean import NativeCompositionBlocked, select_runtime

    checked = []
    tested = set()
    for route in _open_routes(routes):
        if route["status"] != "awaiting_obligations":
            continue
        for item in route["obligations"]:
            if continue_work is not None and not continue_work():
                return checked, checked_runtime
            if len(tested) >= MAX_COUNTEREXAMPLE_OBLIGATIONS:
                return checked, checked_runtime
            proposition = item["proposition"]
            if item["lemma_id"] or proposition in tested:
                continue
            tested.add(proposition)
            scope = {"consequent": general_lean._implication(proposition, context["antecedents"]), "antecedents": []}
            found = lean_counterexamples.candidate(scope)
            if found is None:
                continue
            checked_runtime = checked_runtime or select_runtime(store, statement, lean=lean,
                                                               mathlib_project=mathlib_project)
            count = len(context["antecedents"]) + len(context.get("parameters", ()))
            proof = lean_working_reuse._move_binders(found["proof"], lambda index, _: {"use": index + count})
            node = {"name": "RouteCounterexample", "proposition": lean_reductions.refutation(statement, proposition),
                    "proof": _under_scope(proof, count)}
            try:
                lemma = local_lemmas._derive(store, artifacts, statement, subject, contract, known, node, {},
                                           checked_runtime=checked_runtime, retry=retry)
            except NativeCompositionBlocked:
                raise
            except (ValueError, OSError) as error:
                if isinstance(error, (DatabaseOperationError, ReceiptCommitError)):
                    raise
                checked_runtime.assert_current()
                checked.append({"proposition": proposition, "status": "counterexample_unverified"})
                continue
            identifier = str(lemma["id"])
            known[identifier] = lemma
            result = {"status": "route_refuted", "implication_id": route["implication_id"],
                      "proposition": proposition, "lemma_id": identifier, "witness": found["witness"],
                      "attempt_id": str(lemma["verification_attempt_id"])}
            checked.append(result)
            if previous is not None:
                previous.append(result)
            # A single proved negative is enough to disqualify this route.
            break
    return checked, checked_runtime


def _finite_decision(store, artifacts, statement, context, history, fields, *,
                       output, lean, mathlib_project, checked_runtime, retry):
    from ..proof import lean_counterexamples
    from ..composed_lean import NativeCompositionBlocked, select_runtime

    finite_scope = context
    if context.get("parameters"):
        finite_scope = {
            "consequent": general_lean._implication(context["consequent"], context["antecedents"]),
            "antecedents": [],
        }
    found = lean_counterexamples.candidate(finite_scope)
    refute = found is not None
    if refute:
        details = {"target": "refutation", "method": "finite_counterexample", "witness": found["witness"], **fields}
    else:
        found = lean_counterexamples.boolean_proof(finite_scope)
        if found is None:
            return None
        details = {"target": "proof", "method": "finite_boolean_decision",
                   "assignments_checked": found["assignments_checked"], **fields}
    chosen = checked_runtime or select_runtime(store, statement, lean=lean, mathlib_project=mathlib_project)
    trace = None

    def record(receipt_store, report):
        nonlocal trace
        trace = _link_trace(receipt_store, artifacts, statement["id"], history, report["evidence_id"],
                            verification_attempt_id=report["attempt_id"], **details)

    try:
        result = check(statement["id"], {"format_version": 1, "proof": found["proof"]}, output, lean,
                       refute=refute, checked_runtime=chosen, retry=retry, mathlib_project=mathlib_project,
                       on_receipt=record if history else None)
    except ReceiptCommitError:
        raise
    except NativeCompositionBlocked as error:
        if error.kind == "lake_scope_review_required":
            raise
        key = "counterexample_attempt" if refute else "finite_proof_attempt"
        fields[key] = {"status": "unverified", "obligations": error.details}
        return None
    except (ValueError, OSError) as error:
        if isinstance(error, DatabaseOperationError) and error.retryable:
            raise
        chosen.assert_current()
        key = "counterexample_attempt" if refute else "finite_proof_attempt"
        fields[key] = {"status": "unverified"}
        return None
    return trace if trace is not None else _record(
        artifacts, statement["id"], history, "awaiting_evidence_review", evidence_id=result["evidence_id"],
        verification_attempt_id=result["attempt_id"], **details
    )
