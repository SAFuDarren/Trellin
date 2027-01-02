"""Advance a checked Lean scope with bounded, advisory model proposals."""

from threading import Lock
from uuid import UUID

from research_multiplier import general_lean, local_lemmas
from research_multiplier.workflows import lean_search_parallel, runtime
from research_multiplier.storage import paths
from ..final_lean_local import ReceiptCommitError, check
from ..model_adapters import ModelConfig
from ..models.model_errors import ModelOutputError
from ..policy import lean_budget
from ..policy.lean_model_context import PublicSearchView
from ..policy.lean_search_scope import (
    authorize_model_dispatch,
    load_local_search_scope,
    load_model_search_scope,
)
from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.postgres import DatabaseOperationError, Store
from . import proof_ledger
from ..proof import lean_proof_search, lean_reductions, lean_search_session, lean_working_reuse
from ..storage.artifacts import Artifacts
from .lean_search_model import (
    LANE_GUIDANCE,
    MAX_AUTOMATIC_REPLAYS,
    MAX_COUNTEREXAMPLE_OBLIGATIONS,
    MAX_LOCAL_LEMMAS,
    MAX_PROPOSED_REDUCTIONS,
    MAX_REQUEST_BYTES,
    MAX_ROUNDS,
    NATIVE_GUIDANCE,
    PARAMETER_GUIDANCE,
    PROMPT,
    RANKED_GUIDANCE,
    SEARCH_STRATEGIES,
    SUSTAINED_GUIDANCE,
    WORKBENCH_CODEX_GUIDANCE,
    WORKBENCH_GUIDANCE,
    _candidate,
    _codex_guided,
    _current_locals,
    _known_lemmas,
    _link_trace,
    _local_entry,
    _model_candidate,
    _model_round_key,
    _obligation_key,
    _open_routes,
    _parallel_attempts as _run_parallel_attempts,
    _proposal_payload,
    _propose as _run_propose,
    _record,
    _reduction_record,
    _request,
    _require_public_request,
    _supplied_proof,
    _workbench_focus,
)
from .lean_search_program import (
    _finite_decision,
    _model_usage,
    _program_progress,
    _refute_obligations,
    _review_full,
    _route_states,
    _seed_reductions,
    _try_native,
)


def _load_scope(*args, **kwargs):
    return load_model_search_scope(*args, **kwargs)


def _parallel_attempts(*args, **kwargs):
    kwargs.setdefault("load_scope", _load_scope)
    return _run_parallel_attempts(*args, **kwargs)


def _propose(*args, **kwargs):
    kwargs.setdefault("load_scope", _load_scope)
    return _run_propose(*args, **kwargs)


def search(statement_id, *, rounds=3, confirm_public=False, confirm_local=False, retry=False, lean=None,
           mathlib_project=None, output=None,
           continue_work=None, continuation=None, max_new_rounds=None, strategy="ranked", author_config=None,
           parallel_routes=1, route_stall_limit=3, route_slots=1, policy_id=None, authorize_local=False,
           workbench_guidance_enabled=False, public_model=None, use_public_model=None, budget_policy_id=None):
    """Try deterministic proofs and optionally take one step in a durable search."""
    from ..composed_lean import NativeCompositionBlocked, select_runtime

    if type(rounds) is not int or not 0 <= rounds <= MAX_ROUNDS:
        raise ValueError("Choose a Lean search budget between 0 and 8 rounds.")
    if strategy not in SEARCH_STRATEGIES:
        raise ValueError("Choose a supported Lean search strategy.")
    sustained = max_new_rounds is not None
    ranked = sustained and strategy == "ranked"
    if (type(parallel_routes) is not int or not 1 <= parallel_routes <= 3
            or type(route_stall_limit) is not int or not 1 <= route_stall_limit <= 3
            or type(route_slots) is not int or not 1 <= route_slots <= 3):
        raise ValueError("Use between one and three Lean routes, execution slots and stalled checkpoints.")
    independent = parallel_routes > 1
    if independent and (not ranked or policy_id is None):
        raise ValueError("Parallel Lean work requires a signed ranked progress policy.")
    if (public_model is None) != (use_public_model is None) or (
        public_model is not None and (not rounds or not confirm_public or not sustained or independent
                                      or policy_id is None or author_config is None or continue_work is None)
    ):
        raise ValueError("A connected public model requires an explicitly bound Lean policy.")
    if sustained and (type(max_new_rounds) is not int or not 1 <= max_new_rounds <= MAX_ROUNDS):
        raise ValueError("Choose a positive per-pass Lean search budget of at most 8 rounds.")
    if continuation is not None and not sustained:
        raise ValueError("Continuing a search requires an explicit budget for this pass.")
    if confirm_public and confirm_local:
        raise ValueError("Choose one model scope confirmation.")
    if rounds and not (confirm_public or confirm_local):
        raise ValueError("Use --confirm-public to send the confirmed statement and basis to the configured model.")
    if authorize_local and not (rounds and confirm_local):
        raise ValueError("A private model approval requires explicit local search with model rounds.")
    with Store() as store:
        private = bool(rounds and confirm_local)
        if workbench_guidance_enabled and not (rounds and sustained):
            raise ValueError("Workbench guidance requires a scheduled model pass.")
        statement, frozen, context = load_local_search_scope(
            store, statement_id, allow_restricted=not rounds, private=private,
        )
        artifacts = Artifacts(paths.object_store(), workspace=False)
        history, route_attempts = lean_search_session.restore(
            artifacts, continuation, statement, rounds, include_routes=True,
        )
        session_fields = {"sustained": lean_search_session.marker(statement),
                          "search_strategy": strategy} if sustained else {}
        if ranked:
            session_fields["route_attempts"] = route_attempts
        routes = _route_states(store, statement) if ranked else lean_reductions.statuses(store, statement)
        if ranked:
            routes = lean_search_session.ordered_routes(history, routes)
            session_fields["route_comparison"] = lean_search_session.compare_routes(history, routes)[:8]
        existing = lean_reductions.current_result(routes)
        if existing:
            return _reduction_record(artifacts, statement_id, history, existing, **session_fields)
        if _review_full(store):
            return _record(artifacts, statement_id, history, "awaiting_review_capacity", **session_fields)
        if continue_work is not None and not continue_work():
            return _record(artifacts, statement_id, history, "stopped", **session_fields)
        checked_runtime = None
        try:
            if any(route["status"] == "ready" for route in routes):
                checked_runtime = select_runtime(store, statement, lean=lean, mathlib_project=mathlib_project)
            closed = lean_reductions.close_ready(store, statement, routes=routes, lean=lean,
                                                 mathlib_project=mathlib_project, output=output, retry=retry,
                                                 checked_runtime=checked_runtime, reuse_current=True,
                                                 attempts=route_attempts if ranked else None, continue_work=continue_work)
        except NativeCompositionBlocked as error:
            return _record(artifacts, statement_id, history, error.kind, detail=str(error),
                           obligations=error.details, **session_fields)
        if closed:
            return _reduction_record(artifacts, statement_id, history, closed, **session_fields)
        out = output or paths.runs() / "lean"
        try:
            seeded, checked_runtime = _seed_reductions(
                store, artifacts, statement, frozen, context, routes, lean=lean, mathlib_project=mathlib_project,
                retry=retry, continue_work=continue_work, checked_runtime=checked_runtime,
            )
        except NativeCompositionBlocked as error:
            return _record(artifacts, statement_id, history, error.kind, detail=str(error),
                           obligations=error.details, **session_fields)
        native_fields = dict(session_fields)
        if seeded:
            native_fields["native_obligations"] = seeded
        if any(item["status"] == "lemma_verified" for item in seeded):
            if continue_work is not None and not continue_work():
                return _record(artifacts, statement_id, history, "stopped", **native_fields)
            refreshed = (_route_states(store, statement) if ranked else lean_reductions.statuses(store, statement))
            if ranked:
                refreshed = lean_search_session.ordered_routes(history, refreshed)
                native_fields["route_comparison"] = lean_search_session.compare_routes(history, refreshed)[:8]
            closed = lean_reductions.close_ready(store, statement, routes=refreshed, lean=lean,
                                                 mathlib_project=mathlib_project,
                                                 checked_runtime=checked_runtime, output=out, retry=retry,
                                                 reuse_current=True, attempts=route_attempts if ranked else None,
                                                 continue_work=continue_work)
            if closed:
                if ranked:
                    native_fields["route_comparison"] = lean_search_session.compare_routes(
                        history, _route_states(store, statement, attempts=route_attempts)
                    )[:8]
                return _reduction_record(artifacts, statement_id, history, closed, **native_fields)
        native, attempts = _try_native(statement_id, context, lean=lean, mathlib_project=mathlib_project,
                                       output=out, retry=retry, continue_work=continue_work)
        if attempts:
            native_fields["native_attempts"] = attempts
        if native.get("accepted"):
            native_replay = native.get("native_replay")
            version_id = native_replay["version_id"] if isinstance(native_replay, dict) else None
            return _record(artifacts, statement_id, history, "awaiting_evidence_review", target="proof",
                           evidence_id=native["evidence_id"], verification_attempt_id=native["attempt_id"],
                           theorem_version_id=version_id, **native_fields)
        if native.get("status") == "lake_scope_review_required":
            return _record(artifacts, statement_id, history, "lake_scope_review_required",
                           changes=native["changes"], **native_fields)
        if native.get("status") == "stopped" or (continue_work is not None and not continue_work()):
            return _record(artifacts, statement_id, history, "stopped", **native_fields)
        subject = {"claim_id": str(statement["claim_id"]), "contract_sha256": frozen["contract_sha256"]}
        contract = artifacts.put(frozen["contract_bytes"], raw=True)
        program_trace = None
        checked_candidates = set()
        current_lane = None

        def finish_lane(live_routes):
            if current_lane is not None:
                step, origin = current_lane
                live = next((row for row in live_routes if row["implication_id"] == origin["implication_id"]), origin)
                step["route_checkpoint"] = lean_search_session.lane_checkpoint(
                    history[:step["round"] - 1], origin, live, focus=step.get("focus"),
                )

        def record_refuted_routes(live_routes):
            if not ranked:
                return
            seen = {
                (row["implication_id"], row.get("lemma_id"))
                for row in route_attempts
                if row.get("status") == "route_refuted"
            }
            for item in live_routes:
                if item.get("status") != "refuted_obligation":
                    continue
                for witness in item.get("refuted_obligations", ()):
                    key = (item["implication_id"], witness.get("lemma_id"))
                    if key not in seen:
                        seen.add(key)
                        route_attempts.append({
                            "implication_id": item["implication_id"],
                            "status": "route_refuted",
                            "proposition": witness["proposition"],
                            "lemma_id": witness["lemma_id"],
                        })
            if route_attempts:
                native_fields["route_attempts"] = route_attempts

        active_round_plan = None
        routes_before_round = None
        round_start_index = len(history)

        def program_receipt_fields(receipt_store, reduction_id, work):
            fields = dict(native_fields)
            if reduction_id:
                fields["reduction_id"] = reduction_id
            else:
                fields["method"] = "program"
            if ranked:
                live = _route_states(receipt_store, statement, attempts=route_attempts)
                record_refuted_routes(live)
                finish_lane(live)
                fields["route_comparison"] = lean_search_session.compare_routes(history, live)[:8]
                if independent:
                    fields["route_lanes"] = lean_search_session.lane_states(history, live, route_stall_limit)
                    if active_round_plan is not None and routes_before_round is not None:
                        fields["round_plan"] = active_round_plan
                        fields["round_summary"] = lean_search_session.summarize_round(
                            active_round_plan, routes_before_round, live, history[round_start_index:],
                            known=_known_lemmas(receipt_store, statement_id), goal_closed=True,
                        )
            if work:
                fields["program_obligations"] = [*fields.get("program_obligations", ()), *work]
            return fields

        def trace_program_progress(receipt_store, report, reduction_id, work):
            nonlocal program_trace
            program_trace = _link_trace(receipt_store, artifacts, statement_id, history, report["evidence_id"],
                                        target="proof", verification_attempt_id=report["attempt_id"],
                                        **program_receipt_fields(receipt_store, reduction_id, work))

        try:
            goal, checked_runtime, program_work = _program_progress(
                store, artifacts, statement, frozen, subject, contract, context, checked_runtime=checked_runtime,
                lean=lean, mathlib_project=mathlib_project, output=out, retry=retry, continue_work=continue_work,
                skip={attempt["proposition"] for attempt in seeded},
                on_goal=trace_program_progress if history else None, history=history, sustained=ranked,
                route_attempts=route_attempts if ranked else None, checked_candidates=checked_candidates,
            )
            if ranked and program_work:
                native_fields["route_comparison"] = lean_search_session.compare_routes(
                    history, _route_states(store, statement, attempts=route_attempts)
                )[:8]
            if program_trace is not None:
                return program_trace
            if program_work:
                native_fields["program_obligations"] = program_work
            if goal.get("used_reduction"):
                return _reduction_record(artifacts, statement_id, history, goal, **native_fields)
            if goal:
                return _record(artifacts, statement_id, history, "awaiting_evidence_review", target="proof",
                               evidence_id=goal["evidence_id"], verification_attempt_id=goal["attempt_id"],
                               method="program", **native_fields)
            if continue_work is not None and not continue_work():
                return _record(artifacts, statement_id, history, "stopped", **native_fields)
            if sustained:
                finite_result = _finite_decision(
                    store, artifacts, statement, context, history, native_fields, output=out, lean=lean,
                    mathlib_project=mathlib_project, checked_runtime=checked_runtime, retry=retry,
                )
                if finite_result is not None:
                    return finite_result
            if rounds or (statement["body"]["environment"].get("external") and not attempts):
                checked_runtime = checked_runtime or select_runtime(
                    store, statement, lean=lean, mathlib_project=mathlib_project)
        except NativeCompositionBlocked as error:
            return _record(artifacts, statement_id, history, error.kind, detail=str(error),
                           obligations=error.details, **native_fields)
        if not rounds:
            routes = (_route_states(store, statement, attempts=route_attempts)
                      if ranked else lean_reductions.statuses(store, statement))
            if ranked:
                native_fields["route_comparison"] = lean_search_session.compare_routes(history, routes)[:8]
            return _record(artifacts, statement_id, history, "proof_search_blocked",
                           open_routes=_open_routes(routes), **native_fields)
        authorize_model_dispatch(store, statement, private=private)
        if private:
            config = ModelConfig.from_env("LEAN_AUTHOR", private=True)
            if authorize_local:
                store.query("human", "SELECT rm.authorize_private_lean_model(%s,%s)",
                            statement["id"], store.json(config.private_provenance()))
        else:
            config = author_config() if author_config is not None else ModelConfig.from_env("LEAN_AUTHOR")
        allow_codex_guidance = workbench_guidance_enabled and not private and config.provider == "codex-cli"
        if allow_codex_guidance and public_model is not None:
            from . import workbench_guidance

            allow_codex_guidance = workbench_guidance.connected_installed(store, "verifier")
        guidance_statement_id = statement["id"] if workbench_guidance_enabled and (private or allow_codex_guidance) else None
        guidance_audience = "codex" if allow_codex_guidance else "local"
        prompt = PROMPT.replace("public research statements", "local research statements") if private else PROMPT
        if any(item.get("application") == "native" for item in context["approved_theorems"]):
            prompt += NATIVE_GUIDANCE
        if sustained:
            prompt += SUSTAINED_GUIDANCE
        if ranked:
            prompt += RANKED_GUIDANCE
        if context.get("parameters"):
            prompt = prompt.replace("closed Lean proposition", "Lean proposition in the shared scope")
            prompt = prompt.replace("introducing the original hypotheses first", "introducing the shared parameters and original hypotheses first")
            prompt += PARAMETER_GUIDANCE
        route = fingerprint({
            "statement": statement["statement_sha256"], "prompt": prompt, "scope": context,
            "retired_lemmas": sorted(identifier for identifier, row in _known_lemmas(store, statement_id).items()
                                     if row["status"] != "verified"),
            "privacy": config.private_provenance() if private else None,
            **({"parallel": [parallel_routes, route_stall_limit, LANE_GUIDANCE]} if independent else {}),
            "adapter": [config.provider, config.model, config.family, config.base_url, config.adapter_factory,
                        config.binary, config.max_output_tokens, config.timeout_seconds, config.reasoning_effort],
        })
        epoch = store.query("verifier", "SELECT rm.project_model_epoch() AS epoch")[0]["epoch"]
        current_lemmas = _known_lemmas(store, statement_id)
        discovered = [identifier for step in history for identifier in (step.get("lemma_id"), step.get("reduction_id"))
                      if identifier and current_lemmas.get(identifier, {}).get("status") == "verified"]
        approved = {row["id"] for row in context["approved_theorems"]}
        stop_at = min(rounds, len(history) + max_new_rounds) if sustained else rounds
        batch_denial = None
        while len(history) < stop_at:
            index = len(history) + 1
            if continue_work is not None and not continue_work():
                return _record(artifacts, statement_id, history, "stopped", **native_fields)
            if _review_full(store):
                return _record(artifacts, statement_id, history, "awaiting_review_capacity", **native_fields)
            _, _, current = load_model_search_scope(store, statement_id, private=private)
            if current != context:
                raise ValueError("The usable proof basis changed during Lean search.")
            known = _known_lemmas(store, statement_id)
            if any(known.get(identifier, {}).get("status") != "verified" for identifier in discovered):
                raise ValueError("A local theorem used by this search now needs recheck.")
            routes = (_route_states(store, statement, known=known, attempts=route_attempts)
                      if ranked else lean_reductions.statuses(store, statement))
            public_view = None
            model_routes, model_lemmas = routes, known
            if not private:
                public_view = PublicSearchView.load(store, statement, current, known, routes)
                model_routes, model_lemmas = list(public_view.routes.values()), public_view.lemmas
            model_discovered = [identifier for identifier in discovered if identifier in model_lemmas]
            selector = lean_search_session.focus if ranked else lean_search_session.classic_focus
            focus = selector(history, model_routes) if sustained else None
            if ranked:
                native_fields["route_comparison"] = lean_search_session.compare_routes(history, routes)[:8]
            prepared = None
            if independent:
                remaining = rounds - len(history)
                prepare_width = min(remaining, stop_at - len(history), parallel_routes, route_slots)
                foci, active_round_plan = lean_search_session.plan_round(
                    history, model_routes, prepare_width, route_stall_limit,
                    known=model_lemmas,
                    refutation_for=lambda prop: lean_reductions.refutation(statement, prop),
                    route_attempts=route_attempts,
                )
                routes_before_round = list(routes)
                round_start_index = len(history)
                native_fields["round_plan"] = active_round_plan
                prefix = lean_search_parallel.operation_keys(policy_id, statement, history)
                prepared = lean_search_parallel.recorded(store, artifacts, subject, prefix, route,
                                                         min(remaining, parallel_routes))
                if prepared is None and foci:
                    requests = [_request(store, artifacts, subject, f"{prefix}:{position}", context, index + position - 1,
                                         history, model_lemmas, model_discovered, model_routes, focus=lane, ranked=True,
                                         route_attempts=route_attempts, independent=True, public_view=public_view,
                                         guidance_statement_id=guidance_statement_id if position == 1 else None,
                                         guidance_audience=guidance_audience)
                                for position, lane in enumerate(foci, 1)]
                    prepared = lean_search_parallel.pin(artifacts, route, requests), requests
                if prepared is None:
                    lanes = lean_search_session.lane_states(history, routes, route_stall_limit)
                    if any(lane["paused"] for lane in lanes):
                        native_fields["round_summary"] = lean_search_session.summarize_round(
                            active_round_plan, routes_before_round, routes, [], known=known,
                        )
                        return _record(artifacts, statement_id, history, "proof_search_blocked",
                                       reason="route_stall_limit", route_lanes=lanes,
                                       open_routes=_open_routes(routes), **native_fields)
            if prepared is not None:
                batch_ref, requests = prepared
                calls = _parallel_attempts(
                    store, artifacts, subject, contract, statement, config, context, known, approved, retry,
                    requests=requests, batch_ref=batch_ref, prefix=prefix, start=index, route=route,
                    epoch=epoch, prompt=prompt, continue_work=continue_work, policy_id=policy_id, private=private,
                    slots=route_slots, public_view=public_view, allow_codex_guidance=allow_codex_guidance,
                    load_scope=_load_scope,
                )
                denied = [request["round"] for request, _, attempt in calls if attempt is None]
                native_fields["parallel_batch"] = {"request_count": len(requests), "record": batch_ref,
                                                   "denied_rounds": denied}
                if denied:
                    batch_denial = "goal_call_budget"
            else:
                operation = f"lean-search-v3:{route}:{index}:{fingerprint(history)}"
                if independent or public_model is not None:
                    operation = "lean-planner-v1:" + fingerprint({"policy": str(policy_id), "search": operation})
                key = _model_round_key(store, subject, operation, epoch)
                request = _request(store, artifacts, subject, key, context, index, history, model_lemmas,
                                   model_discovered, model_routes, focus=focus, ranked=ranked,
                                   route_attempts=route_attempts, public_view=public_view,
                                   guidance_statement_id=guidance_statement_id, guidance_audience=guidance_audience)
                allowed = approved | {item["id"] for item in request["checked_local_lemmas"]}
                try:
                    attempt = _propose(store, artifacts, subject, contract, statement, config, request, allowed, retry,
                                       key=key, route=route, prompt=prompt, continue_work=continue_work, private=private,
                                       policy_id=policy_id, allow_codex_guidance=allow_codex_guidance,
                                       public_model=public_model, use_public_model=use_public_model,
                                       budget_policy_id=budget_policy_id, load_scope=_load_scope)
                except lean_budget.Inactive:
                    return {"status": "stopped"}
                except lean_budget.Exhausted:
                    return _record(artifacts, statement_id, history, "budget_exhausted", reason="goal_call_budget",
                                   **native_fields)
                calls = [(request, allowed, attempt)]
            admissions = []
            for request, allowed, attempt in calls:
                if attempt is None:
                    continue
                model = attempt["return"].get("model")
                if guidance_statement_id is not None and model:
                    hints = request.get("workbench_guidance", [])
                    if hints:
                        from . import workbench_guidance

                        workbench_guidance.submitted(
                            store, guidance_statement_id, [hint["id"] for hint in hints], attempt["id"],
                        )
                index = len(history) + 1
                step = {"round": index, "model_attempt_id": attempt["id"], "proposal": attempt["artifact"],
                        "status": "proposal_unadmitted"}
                if public_model is not None and model is not None:
                    step["model_provider"] = model["provider"]
                if allow_codex_guidance and _codex_guided(config, private, request):
                    if model is not None:
                        step["model_provider"] = model["provider"]
                    step["workbench_focus_node_id"] = _workbench_focus(request)
                if sustained:
                    step["focus"] = request["search_focus"]
                if ranked:
                    step["usage"] = _model_usage(store, attempt)
                if index != request["round"]:
                    step["request_round"] = request["round"]
                admissions.append((request, allowed, attempt, step))
                history.append(step)
            for request, allowed, attempt, step in admissions:
                index = step["round"]
                if continue_work is not None and not continue_work():
                    return _record(artifacts, statement_id, history, "stopped", **native_fields)
                current_lane = None
                if prepared is not None:
                    [origin] = request["open_routes"]
                    current_lane = step, origin
                if attempt["return"]["finding"] == "no_result":
                    error = attempt["result"]
                    failure = error.get("failure", {}).get("code")
                    if failure == "project_budget_exhausted":
                        step.pop("route_checkpoint", None)
                        step.update(status="budget_blocked", reason="project_model_allowance")
                        if independent:
                            batch_denial = "project_model_allowance"
                            continue
                        return _record(artifacts, statement_id, history, "budget_exhausted",
                                       reason="project_model_allowance", open_routes=_open_routes(routes), **native_fields)
                    step.update(status="proposal_failed", reason=error["failure_reason"],
                                failure_code=failure or "no_usable_proposal")
                    if failure == "invalid_output":
                        step["feedback"] = "Return exactly one supported action using only listed IDs and no extra premises."
                        continue
                    if independent:
                        continue
                    return _record(artifacts, statement_id, history, "proposal_failed", **native_fields)
                finish_lane(routes)
                candidate = _model_candidate(attempt["result"], allowed,
                                             workbench_reply=allow_codex_guidance and _codex_guided(config, private, request))
                if "workbench_reply" in candidate:
                    step["workbench_reply"] = candidate["workbench_reply"]
                action = candidate["action"]
                step["action"] = action
                if action == "blocked":
                    step.update(status="blocked", reason=candidate["reason"])
                    open_routes = _open_routes(routes)
                    if sustained:
                        step["feedback"] = "The current method stalled. Try another route from the same confirmed basis."
                        continue
                    if len(open_routes) > 1 and index < rounds and not any(
                            earlier.get("status") == "blocked" for earlier in history[:-1]):
                        step["feedback"] = "Try another checked route before stopping."
                        continue
                    return _record(artifacts, statement_id, history, "blocked", open_routes=open_routes, **native_fields)

                if sustained:
                    step["candidate_sha256"] = candidate_hash = fingerprint(
                        {key: value for key, value in candidate.items() if key not in {"method", "workbench_reply"}}
                    )
                    if any(older.get("candidate_sha256") == candidate_hash for older in history[:index - 1]):
                        step.update(status="duplicate_candidate",
                                    feedback="This exact candidate was already tried. Use a different method.")
                        continue

                # Recheck scope and admissibility when the model hands control back.
                _, _, current = load_model_search_scope(store, statement_id, private=private)
                if current != context:
                    raise ValueError("The usable proof basis changed during Lean search.")
                known = _known_lemmas(store, statement_id)
                _current_locals(request, known)
                trace = None
                try:
                    if action in {"lemma", "reduction"}:
                        def record_lemma(row):
                            assert attempt is not None
                            try:
                                store.query("verifier", "SELECT rm.record_lean_lemma_proposal(%s,%s)",
                                            row["id"], attempt["id"])
                            except ValueError as error:
                                raise ReceiptCommitError(f"Could not record the checked lemma and its provenance: {error}") from None

                        if action == "reduction":
                            obligations = candidate["obligations"]
                            proposition_key = lean_search_session.obligation_key if ranked else lean_proof_search.canonical
                            key_set = frozenset(map(proposition_key, obligations))
                            if len(key_set) != len(obligations) or proposition_key(context["consequent"]) in key_set:
                                step.update(status="rejected", feedback="Use distinct intermediate obligations without restating the goal.")
                                continue
                            # Duplicate detection uses the recorded input to this model round so that a
                            # process restarting after a successful registration can replay the same step.
                            if (sustained and _obligation_key(obligations, ranked=ranked)
                                    in request.get("checked_route_keys", [])
                                    or any(key_set == frozenset(proposition_key(item["proposition"])
                                                               for item in route["obligations"])
                                           for route in request.get("open_routes", []))):
                                step.update(status="rejected", feedback="This route already exists. Try another intermediate statement.")
                                continue
                            if sum(item.get("status") == "route_checked" for item in history) >= MAX_PROPOSED_REDUCTIONS:
                                step.update(status="rejected", feedback="Use a checked route or establish an existing obligation.")
                                continue
                            row = lean_reductions.register_checked(
                                store, artifacts, statement, subject, contract, known,
                                {"format_version": 1, "obligations": obligations, "proof": candidate["proof"]},
                                checked_runtime=checked_runtime, retry=retry, on_receipt=record_lemma,
                            )
                            step.update(status="route_checked", reduction_id=str(row["id"]), obligations=obligations,
                                        feedback="The implication is checked. Establish its obligations from the confirmed scope.")
                            if "method" in candidate:
                                step["method"] = candidate["method"]
                        else:
                            row = local_lemmas._derive(
                                store, artifacts, statement, subject, contract, known,
                                {"name": f"L{index}", "proposition": candidate["proposition"], "proof": candidate["proof"]},
                                {}, checked_runtime=checked_runtime, retry=retry, on_receipt=record_lemma,
                            )
                            step.update(status="lemma_verified", lemma_id=str(row["id"]))
                        identifier = str(row["id"])
                        if identifier not in discovered:
                            discovered.append(identifier)
                        step["verification_attempt_id"] = str(row["verification_attempt_id"])
                    else:
                        submission = {"format_version": 1, "proof": candidate["proof"]}

                        def record(receipt_store, result):
                            nonlocal trace
                            fields = dict(native_fields)
                            if independent:
                                live = _route_states(receipt_store, statement, attempts=route_attempts)
                                record_refuted_routes(live)
                                finish_lane(live)
                                fields["route_lanes"] = lean_search_session.lane_states(history, live, route_stall_limit)
                                if active_round_plan is not None and routes_before_round is not None:
                                    fields["round_plan"] = active_round_plan
                                    fields["round_summary"] = lean_search_session.summarize_round(
                                        active_round_plan, routes_before_round, live, history[round_start_index:],
                                        known=_known_lemmas(receipt_store, statement_id), goal_closed=True,
                                    )
                            completed = list(history)
                            completed[index - 1] = {
                                **step, "status": "awaiting_evidence_review", "evidence_id": result["evidence_id"],
                                "verification_attempt_id": result["attempt_id"],
                            }
                            trace = _link_trace(receipt_store, artifacts, statement_id, completed,
                                                result["evidence_id"], target=action, **fields)

                        check(statement_id, submission, out, lean, retry=retry, mathlib_project=mathlib_project,
                              refute=action == "refutation", checked_runtime=checked_runtime, on_receipt=record)
                except ReceiptCommitError:
                    raise
                except NativeCompositionBlocked as error:
                    step.update(status="proof_search_blocked", reason=str(error)[:1500], obligations=error.details,
                                feedback="Leave this as an open proof obligation. Try a different derivation from the confirmed basis.")
                    if error.kind == "lake_scope_review_required":
                        return _record(artifacts, statement_id, history, error.kind, **native_fields)
                except (ValueError, OSError) as error:
                    if isinstance(error, DatabaseOperationError) and error.retryable:
                        raise
                    checked_runtime.assert_current()
                    step.update(status="rejected", reason=str(error)[:1500],
                                feedback="The native checker rejected that proof. Recheck the binder types, antecedents and references.")
                else:
                    if action not in {"lemma", "reduction"}:
                        return trace

                    planned = None
                    if action == "reduction" and "obligation_proofs" in candidate:
                        planned = (candidate["obligations"], candidate["obligation_proofs"], record_lemma)
                    try:
                        goal, checked_runtime, work = _program_progress(
                            store, artifacts, statement, frozen, subject, contract, context, checked_runtime=checked_runtime,
                            lean=lean, mathlib_project=mathlib_project, output=out, retry=retry,
                            continue_work=continue_work, on_goal=trace_program_progress, history=history, sustained=ranked,
                            route_attempts=route_attempts if ranked else None, checked_candidates=checked_candidates,
                            planned=planned,
                        )
                    except NativeCompositionBlocked as error:
                        step.update(obligations=error.details)
                        if error.kind == "lake_scope_review_required":
                            return _record(artifacts, statement_id, history, error.kind, **native_fields)
                    else:
                        if program_trace is not None:
                            return program_trace
                        if work:
                            native_fields.setdefault("program_obligations", []).extend(work)
                        if goal.get("used_reduction"):
                            return _reduction_record(artifacts, statement_id, history, goal, **native_fields)
                        if ranked and not goal and (action == "lemma" or current_lane is not None):
                            live_routes = _route_states(store, statement, attempts=route_attempts)
                            record_refuted_routes(live_routes)
                            finish_lane(live_routes)
                            if action == "lemma":
                                advanced = lean_search_session.obligation_progress(routes, live_routes)
                                step["obligation_progress"] = "verified" if advanced else "unchanged"
                                if not advanced:
                                    step["feedback"] = "The lemma is checked. The open proof duties have not changed."
            if independent:
                break
        status = "search_continues" if sustained and len(history) < rounds and not batch_denial else "budget_exhausted"
        if batch_denial:
            native_fields["reason"] = batch_denial
        known_final = _known_lemmas(store, statement_id)
        routes = (_route_states(store, statement, known=known_final, attempts=route_attempts)
                  if ranked else lean_reductions.statuses(store, statement))
        if ranked:
            record_refuted_routes(routes)
            native_fields["route_comparison"] = lean_search_session.compare_routes(history, routes)[:8]
            routes = lean_search_session.ordered_routes(history, routes)
        if independent:
            native_fields["route_lanes"] = lean_search_session.lane_states(history, routes, route_stall_limit)
            if active_round_plan is not None and routes_before_round is not None:
                native_fields["round_plan"] = active_round_plan
                native_fields["round_summary"] = lean_search_session.summarize_round(
                    active_round_plan, routes_before_round, routes, history[round_start_index:],
                    known=known_final,
                )
        return _record(artifacts, statement_id, history, status,
                       open_routes=_open_routes(routes), **native_fields)
