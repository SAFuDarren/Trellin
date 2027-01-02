"""Validate the small per-policy search checkpoint and choose the next method."""

from decimal import Decimal
from uuid import UUID

from .lean_working_reuse import match_key as obligation_key


FORMAT = 1
_HISTORY_FIELDS = (
    "action", "status", "feedback", "reason", "lemma_id", "reduction_id", "obligations", "focus", "method",
    "obligation_progress",
)
MAX_HISTORY_TEXT = 600
MAX_ROUTE_ATTEMPTS = 32
_STALLED = {"blocked", "rejected", "proof_search_blocked", "duplicate_candidate"}
_RECOVERABLE_BUDGET = {"budget_blocked"}
_UNUSABLE_PROPOSAL = {"proposal_failed", "budget_blocked", "proposal_unadmitted"}


def restore(artifacts, reference, statement, rounds, *, include_routes=False):
    if reference is None:
        return ([], []) if include_routes else []
    checkpoint = artifacts.read_json(reference)
    history = checkpoint.get("rounds") if isinstance(checkpoint, dict) else None
    if (not isinstance(history, list) or len(history) > rounds
            or checkpoint.get("statement_id") != str(statement["id"])
            or checkpoint.get("sustained") != marker(statement)):
        raise ValueError("The search checkpoint does not match this confirmed Lean statement and budget.")
    attempts = set()
    for index, step in enumerate(history, 1):
        if (not isinstance(step, dict) or step.get("round") != index
                or not isinstance(step.get("status"), str)):
            raise ValueError("The search checkpoint has invalid round history.")
        try:
            attempt = UUID(str(step["model_attempt_id"]))
        except (KeyError, ValueError):
            raise ValueError("The search checkpoint has an invalid model attempt.") from None
        if attempt in attempts:
            raise ValueError("The search checkpoint repeats a model attempt.")
        attempts.add(attempt)
        if "route_checkpoint" in step:
            progress = step["route_checkpoint"]
            if (not isinstance(progress, dict) or set(progress) != {"verified", "pending", "stalled"}
                    or any(type(value) is not int or not 0 <= value <= 8 for value in progress.values())):
                raise ValueError("The search checkpoint has invalid route progress.")
    while history and history[-1]["status"] in _RECOVERABLE_BUDGET:
        history = history[:-1]
    if not include_routes:
        return history
    routes = checkpoint.get("route_attempts", [])
    if (not isinstance(routes, list) or len(routes) > MAX_ROUTE_ATTEMPTS
            or any(not isinstance(row, dict) or not isinstance(row.get("implication_id"), str)
                   or row.get("status") not in {"closure_rejected", "route_refuted"}
                   or (row["status"] == "closure_rejected" and (
                       not isinstance(row.get("obligation_lemma_ids"), list)
                       or len(row["obligation_lemma_ids"]) > 8
                       or any(not isinstance(value, str) for value in row["obligation_lemma_ids"])))
                   for row in routes)):
        raise ValueError("The search checkpoint has invalid route history.")
    return history, routes


def marker(statement):
    return {"version": FORMAT, "statement_sha256": statement["statement_sha256"]}


def model_history(history, sustained):
    fields = _HISTORY_FIELDS if sustained else ("action", "status", "feedback")
    rows = [{key: step[key] for key in fields if key in step} for step in history]
    if sustained:
        for row in rows:
            for key in ("feedback", "reason"):
                if key in row:
                    row[key] = row[key][:MAX_HISTORY_TEXT]
            if "obligations" in row:
                row["obligations"] = [
                    item[:MAX_HISTORY_TEXT] if isinstance(item, str)
                    else item.get("proposition", "")[:MAX_HISTORY_TEXT]
                    for item in row["obligations"][:4]
                ]
            if "focus" in row and "proposition" in row["focus"]:
                row["focus"] = {**row["focus"], "proposition": row["focus"]["proposition"][:MAX_HISTORY_TEXT]}
    return rows


def _stalled(step):
    status = step.get("status")
    if status == "proposal_failed":
        # Before typed failures, single-route ranking used this undifferentiated status.
        return "failure_code" not in step and "route_checkpoint" not in step
    if status in _UNUSABLE_PROPOSAL:
        return False
    # A bounded counterexample check that finds no witness or raises an unverified objection
    # keeps candidate status and does not count as a proving stall.
    if (step.get("focus") or {}).get("triage") == "counterexample_check" and status == "blocked":
        return False
    return status in _STALLED or step.get("obligation_progress") == "unchanged"


def obligation_progress(before, after):
    """Measure a verified obligation or a verified rejection of an open route."""
    def verified(routes):
        return {obligation_key(item["proposition"]) for route in routes for item in route["obligations"]
                if item["lemma_id"]}

    open_before = {route["implication_id"] for route in before if route["status"] == "awaiting_obligations"}
    refuted = any(route["implication_id"] in open_before and route["status"] == "refuted_obligation" for route in after)
    return bool(refuted or verified(after) - verified(before))


def _obligation_failures(history):
    attempts = {}
    for step in history:
        if not _stalled(step):
            continue
        focus = step.get("focus", {})
        if focus.get("method") == "key_lemma" and focus.get("proposition"):
            key = obligation_key(focus["proposition"])
            attempts[key] = attempts.get(key, 0) + 1
    # The same proposition under this frozen scope is a single obligation,
    # even when more than one independently checked route needs it.
    return attempts


def _comparison(routes, attempts, usage):
    comparison = []
    for route in routes:
        if route["status"] not in {"awaiting_obligations", "ready", "goal_checked", "refuted_obligation",
                                  "closure_rejected"}:
            continue
        pending = [obligation_key(item["proposition"]) for item in route["obligations"] if not item["lemma_id"]]
        total = len(route["obligations"])
        comparison.append({
            "implication_id": route["implication_id"], "status": route["status"],
            "verified_obligations": total - len(pending), "total_obligations": total,
            "pending_obligations": len(pending),
            "untried_obligations": sum(not attempts.get(proposition) for proposition in pending),
            "stalled_attempts": sum(attempts.get(proposition, 0) for proposition in pending),
            "refuted_obligations": len(route.get("refuted_obligations", ())),
            **usage.get(route["implication_id"], {}),
        })
    comparison.sort(key=_route_rank)
    return comparison


def compare_routes(history, routes):
    """Order eligible reductions by checked work, unresolved failures and recorded effort."""
    usage = {}
    for step in history:
        identifier = (step.get("focus") or {}).get("implication_id") or step.get("reduction_id")
        if identifier is None:
            continue
        counts = usage.setdefault(identifier, {"model_rounds": 0})
        counts["model_rounds"] += 1
        for key, value in step.get("usage", {}).items():
            if key == "cost_usd":
                counts[key] = str(Decimal(counts.get(key, "0")) + Decimal(value))
            elif type(value) is int:
                counts[key] = counts.get(key, 0) + value
    return _comparison(routes, _obligation_failures(history), usage)


def _route_rank(route):
    return ({"goal_checked": 0, "ready": 1, "awaiting_obligations": 2,
             "refuted_obligation": 3, "closure_rejected": 4}[route["status"]],
            not route["untried_obligations"], route["pending_obligations"], -route["verified_obligations"],
            route["stalled_attempts"], route.get("model_rounds", 0))


def ordered_routes(history, routes):
    ranks = {item["implication_id"]: rank for rank, item in enumerate(compare_routes(history, routes))}
    return sorted(routes, key=lambda route: ranks.get(route["implication_id"], len(ranks)))


def focus(history, routes):
    attempts = _obligation_failures(history)
    ordered = ordered_routes(history, routes)
    pending = [
        (route["implication_id"], item["proposition"], obligation_key(item["proposition"]))
        for route in ordered if route["status"] == "awaiting_obligations"
        for item in route["obligations"] if not item["lemma_id"]
    ]
    fresh = next(((identifier, proposition) for identifier, proposition, key in pending if key not in attempts),
                 None)
    if fresh is not None:
        identifier, proposition = fresh
        return {"method": "key_lemma", "implication_id": identifier, "proposition": proposition}
    last = history[-1] if history else {}
    old_method = (last.get("focus") or {}).get("method")
    if _stalled(last):
        tried_refutation = any((step.get("focus") or {}).get("method") == "refutation" for step in history)
        if old_method == "alternative_route" and not tried_refutation:
            return {"method": "refutation"}
        if pending and (old_method == "refutation" or old_method == "alternative_route" and tried_refutation):
            identifier, proposition, _ = min(pending, key=lambda entry: attempts.get(entry[2], 0))
            return {"method": "key_lemma", "implication_id": identifier, "proposition": proposition}
        return {"method": "alternative_route"}
    if pending or any(route["status"] in {"refuted_obligation", "closure_rejected"} for route in routes):
        return {"method": "alternative_route"}
    return {"method": "advance_goal"}


def classic_focus(history, routes):
    last = history[-1] if history else {}
    failed_routes = {
        step["focus"]["implication_id"]
        for step in history
        if step["status"] in _STALLED and step.get("focus", {}).get("implication_id")
    }
    pending = [(route, item) for route in routes if route["status"] == "awaiting_obligations"
               for item in route["obligations"] if not item["lemma_id"]]
    available = [(route, item) for route, item in pending if route["implication_id"] not in failed_routes]
    if last.get("status") in _STALLED:
        previous = last.get("focus", {}).get("method")
        if (previous == "alternative_route"
                and not any(step.get("focus", {}).get("method") == "refutation" for step in history)):
            return {"method": "refutation"}
        return {"method": "alternative_route"}
    if available:
        route, item = min(available, key=lambda pair: sum(not item["lemma_id"] for item in pair[0]["obligations"]))
        return {"method": "key_lemma", "implication_id": route["implication_id"],
                "proposition": item["proposition"]}
    if pending:
        return {"method": "alternative_route"}
    return {"method": "advance_goal"}


def lane_history(history, identifier):
    """Expose only the route's own prior proposals and feedback to its author."""
    return [step for step in history if (step.get("focus") or {}).get("implication_id") == identifier]


def _lane_stalls(history, route):
    checkpoint = None
    stalled = 0
    for step in lane_history(history, route["implication_id"]):
        progress = step.get("route_checkpoint")
        if progress is None:
            continue
        # Older runs recorded a checkpoint even if the provider returned no usable proposal.
        usable = step["status"] not in _UNUSABLE_PROPOSAL
        if checkpoint is None:
            stalled = progress["stalled"] if usable else 0
        else:
            if progress["verified"] > checkpoint["verified"]:
                stalled = 0
            stalled = min(progress["stalled"], stalled + usable)
        checkpoint = progress
    verified = sum(bool(item["lemma_id"]) for item in route["obligations"])
    return stalled if checkpoint and verified <= checkpoint["verified"] else 0


def lane_checkpoint(history, before, after, *, focus=None):
    """Measure useful progress in this route after one independently drafted proposal."""
    previous = sum(bool(item["lemma_id"]) for item in before["obligations"])
    verified = sum(bool(item["lemma_id"]) for item in after["obligations"])
    progressed = verified > previous or after["status"] in {"refuted_obligation", "goal_checked"}
    prior_stalls = _lane_stalls(history, before)
    if (focus or {}).get("triage") == "counterexample_check" and not progressed:
        stalled = prior_stalls
    else:
        stalled = 0 if progressed else prior_stalls + 1
    return {"verified": verified, "pending": len(after["obligations"]) - verified, "stalled": stalled}


def lane_states(history, routes, stall_limit):
    states = compare_routes(history, routes)
    live = {row["implication_id"]: row for row in routes}
    for row in states:
        stalled = _lane_stalls(history, live[row["implication_id"]])
        row["stalled_checkpoints"] = stalled
        row["paused"] = row["status"] == "awaiting_obligations" and stalled >= stall_limit
    return states


def parallel_foci(history, routes, width, stall_limit):
    """Assign one distinct live obligation per route in the next bounded pass."""
    if width <= 0:
        return []
    choices = {}
    owners = {}
    skipped = []
    live = {row["implication_id"]: row for row in routes}
    for row in lane_states(history, routes, stall_limit):
        if row["status"] != "awaiting_obligations" or row["paused"]:
            continue
        identifier = row["implication_id"]
        tried = _obligation_failures(lane_history(history, identifier))
        targets = {}
        for item in live[identifier]["obligations"]:
            if not item["lemma_id"]:
                proposition = item["proposition"]
                targets.setdefault(obligation_key(proposition), proposition)
        choices[identifier] = dict(sorted(targets.items(), key=lambda entry: tried.get(entry[0], 0)))
        for key in choices[identifier]:
            if key not in owners:
                owners[key] = identifier
                break
        else:
            skipped.append(identifier)
        if len(owners) == width:
            break

    # Preserve a full greedy pass. Only move an earlier route if a chain of
    # alternatives reaches a free target, adding one more independent request.
    def assign(identifier, seen):
        for key in choices[identifier]:
            if key in seen:
                continue
            seen.add(key)
            if key not in owners or assign(owners[key], seen):
                owners[key] = identifier
                return True
        return False

    for identifier in skipped:
        if len(owners) == width:
            break
        assign(identifier, set())

    selected = {identifier: key for key, identifier in owners.items()}
    return [{"method": "key_lemma", "implication_id": identifier, "proposition": targets[selected[identifier]]}
            for identifier, targets in choices.items() if identifier in selected]


def _counterexample_checked_keys(history):
    """Return obligation keys that already completed a usable bounded counterexample check."""
    checked = set()
    for step in history:
        if step.get("status") in _UNUSABLE_PROPOSAL:
            continue
        focus = step.get("focus") or {}
        if focus.get("triage") == "counterexample_check" and focus.get("proposition"):
            checked.add(obligation_key(focus["proposition"]))
    return checked


def _reusable_lemma_ids(routes, known=None):
    """List verified local lemma IDs that remain reusable across routes."""
    ids = []
    seen = set()
    if known:
        for identifier, row in known.items():
            if row.get("status") == "verified" and identifier not in seen:
                seen.add(identifier)
                ids.append(str(identifier))
    for route in routes:
        for item in route.get("obligations", ()):
            lemma_id = item.get("lemma_id")
            if lemma_id and str(lemma_id) not in seen:
                seen.add(str(lemma_id))
                ids.append(str(lemma_id))
    return ids


def _route_method_label(history, route, index):
    identifier = route["implication_id"]
    for step in reversed(history):
        if step.get("reduction_id") == identifier and isinstance(step.get("method"), str) and step["method"].strip():
            return step["method"].strip()
    pending = [item["proposition"] for item in route.get("obligations", ()) if not item.get("lemma_id")]
    if len(route.get("obligations", ())) >= 2:
        return f"Multi-step reduction route {index} ({len(pending)} open obligations)"
    return f"Direct branch route {index}"


def diagnose_upstream_stalls(history, routes, *, known=None):
    """Detect faulty upstream reductions where >=2 unresolved obligations stalled (ignoring adapter faults)."""
    reusable = _reusable_lemma_ids(routes, known)
    implication_ids = {route["implication_id"] for route in routes}
    preserved = [lemma_id for lemma_id in reusable if lemma_id not in implication_ids]
    replans = []
    for route in routes:
        if route.get("status") != "awaiting_obligations":
            continue
        identifier = route["implication_id"]
        pending_by_key = {
            obligation_key(item["proposition"]): item["proposition"]
            for item in route.get("obligations", ())
            if not item.get("lemma_id")
        }
        if len(pending_by_key) < 2:
            continue
        stalled_keys = []
        for step in history:
            if not _stalled(step):
                continue
            focus = step.get("focus") or {}
            if focus.get("implication_id") != identifier or not focus.get("proposition"):
                continue
            key = obligation_key(focus["proposition"])
            if key in pending_by_key and key not in stalled_keys:
                stalled_keys.append(key)
        if len(stalled_keys) >= 2:
            replans.append({
                "faulty_implication_id": identifier,
                "failed_obligations": [pending_by_key[key] for key in stalled_keys],
                "preserved_lemmas": preserved,
                "reason": "shared_upstream_reduction_stalled",
            })
    return replans


def _already_replanned(history):
    """Return faulty implication IDs that already received a usable upstream replan proposal."""
    done = set()
    for step in history:
        if step.get("status") in _UNUSABLE_PROPOSAL:
            continue
        focus = step.get("focus") or {}
        if focus.get("method") == "alternative_route" and focus.get("implication_id"):
            done.add(focus["implication_id"])
    return done


def plan_round(history, routes, width, stall_limit, *, known=None, refutation_for=None, route_attempts=()):
    """Plan distinct parallel directions, bounded counterexample triage, and single upstream replans."""
    round_index = sum(1 for step in history if step.get("status") not in _UNUSABLE_PROPOSAL) + 1
    excluded_refuted = sorted({
        *(route["implication_id"] for route in routes if route.get("status") == "refuted_obligation"),
        *(row["implication_id"] for row in route_attempts if row.get("status") == "route_refuted"),
    })
    reusable = _reusable_lemma_ids(routes, known)
    upstream_replans = diagnose_upstream_stalls(history, routes, known=known)
    already_replanned = _already_replanned(history)
    pending_replans = [item for item in upstream_replans if item["faulty_implication_id"] not in already_replanned]
    faulty_ids = {item["faulty_implication_id"] for item in pending_replans}

    live = {route["implication_id"]: route for route in routes}
    checked_ce = _counterexample_checked_keys(history)
    foci = []
    directions = []

    # 1. Emit one upstream replan per faulty reduction sharing >=2 stalled obligations.
    for item in pending_replans:
        if len(foci) >= width:
            break
        identifier = item["faulty_implication_id"]
        route = live[identifier]
        focus = {"method": "alternative_route", "implication_id": identifier}
        foci.append(focus)
        directions.append({
            "direction_id": f"dir-{len(directions) + 1}",
            "implication_id": identifier,
            "method": "Upstream replacement decomposition",
            "target_obligation": item["failed_obligations"][0],
            "triage": "upstream_replan",
            "prerequisites": item["preserved_lemmas"],
            "candidate_assumptions": item["failed_obligations"],
        })

    # 2. Fill remaining parallel slots with distinct obligations from healthy open routes.
    remaining_width = max(0, width - len(foci))
    healthy_routes = [route for route in routes if route["implication_id"] not in faulty_ids]
    selected_foci = parallel_foci(history, healthy_routes, remaining_width, stall_limit)
    for idx, focus in enumerate(selected_foci, len(directions) + 1):
        identifier = focus["implication_id"]
        route = live[identifier]
        proposition = focus["proposition"]
        prop_key = obligation_key(proposition)
        prerequisites = [str(item["lemma_id"]) for item in route.get("obligations", ()) if item.get("lemma_id")]
        candidates = [item["proposition"] for item in route.get("obligations", ()) if not item.get("lemma_id")]
        expensive_candidate = len(route.get("obligations", ())) >= 2 and prop_key not in checked_ce
        triage = "prove"
        counterexample_target = None
        enriched_focus = dict(focus)
        if expensive_candidate and refutation_for is not None:
            counterexample_target = refutation_for(proposition)
            if counterexample_target:
                triage = "counterexample_check"
                enriched_focus["triage"] = "counterexample_check"
                enriched_focus["counterexample_proposition"] = counterexample_target
        foci.append(enriched_focus)
        direction = {
            "direction_id": f"dir-{idx}",
            "implication_id": identifier,
            "method": _route_method_label(history, route, idx),
            "target_obligation": proposition,
            "triage": triage,
            "prerequisites": prerequisites,
            "candidate_assumptions": candidates,
        }
        if counterexample_target is not None:
            direction["counterexample_target"] = counterexample_target
        directions.append(direction)

    plan = {
        "round_index": round_index,
        "strategy": "parallel_routes",
        "directions": directions,
        "excluded_refuted_routes": excluded_refuted,
        "upstream_replans": upstream_replans,
        "reusable_lemmas": reusable,
    }
    return foci, plan


def summarize_round(round_plan, routes_before, routes_after, round_steps, *, known=None, goal_closed=False):
    """Record what was checked, what failed, which dependencies unlocked, and why the next plan changed."""
    checked = []
    failed = []
    adapter_only_fault = bool(round_steps)
    for step in round_steps:
        status = step.get("status")
        focus = step.get("focus") or {}
        implication_id = focus.get("implication_id") or step.get("reduction_id")
        if status in {"lemma_verified", "route_checked", "awaiting_evidence_review"}:
            adapter_only_fault = False
            checked.append({
                "round": step.get("round"),
                "status": status,
                **({"implication_id": implication_id} if implication_id else {}),
                **({"lemma_id": step["lemma_id"]} if step.get("lemma_id") else {}),
                **({"reduction_id": step["reduction_id"]} if step.get("reduction_id") else {}),
            })
        elif status in {"blocked", "rejected", "proof_search_blocked", "duplicate_candidate", "proposal_failed"}:
            if status != "proposal_failed":
                adapter_only_fault = False
            failed.append({
                "round": step.get("round"),
                "status": status,
                **({"implication_id": implication_id} if implication_id else {}),
                **({"failure_code": step["failure_code"]} if step.get("failure_code") else {}),
                **({"reason": step["reason"]} if step.get("reason") else {}),
            })
        else:
            adapter_only_fault = False

    before_verified = {
        obligation_key(item["proposition"])
        for route in routes_before
        for item in route.get("obligations", ())
        if item.get("lemma_id")
    }
    unlocked = []
    for route in routes_after:
        for item in route.get("obligations", ()):
            if item.get("lemma_id") and obligation_key(item["proposition"]) not in before_verified:
                if item["proposition"] not in unlocked:
                    unlocked.append(item["proposition"])

    before_refuted = {route["implication_id"] for route in routes_before if route.get("status") == "refuted_obligation"}
    refuted_routes = sorted(
        route["implication_id"]
        for route in routes_after
        if route.get("status") == "refuted_obligation" and route["implication_id"] not in before_refuted
    )
    next_replans = diagnose_upstream_stalls(round_steps, routes_after, known=known)
    reusable = _reusable_lemma_ids(routes_after, known)

    if goal_closed:
        change_reason = "goal_closed"
    elif refuted_routes:
        change_reason = "route_refuted"
    elif round_plan.get("upstream_replans") or next_replans:
        change_reason = "upstream_replan"
    elif unlocked or checked:
        change_reason = "obligation_verified"
    elif adapter_only_fault:
        change_reason = "adapter_fault_unchanged"
    else:
        change_reason = "unchanged"

    return {
        "round_index": round_plan["round_index"],
        "planned_directions": len(round_plan.get("directions", ())),
        "checked": checked,
        "failed": failed,
        "refuted_routes": refuted_routes,
        "unlocked_dependencies": unlocked,
        "preserved_lemmas": reusable,
        "upstream_replans": round_plan.get("upstream_replans", []),
        "plan_change_reason": change_reason,
    }
