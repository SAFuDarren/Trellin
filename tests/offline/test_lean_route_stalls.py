# SPDX-License-Identifier: Apache-2.0

import pytest

from research_multiplier.proof import lean_search_session


pytestmark = pytest.mark.offline


def _route(identifier, *targets):
    return {
        "implication_id": identifier,
        "status": "awaiting_obligations",
        "obligations": [{"proposition": text, "lemma_id": None} for text in targets],
    }


def _assignments(routes, width, history=()):
    foci = lean_search_session.parallel_foci(history, routes, width, stall_limit=2)
    assert all(step["method"] == "key_lemma" for step in foci)
    return [(step["implication_id"], step["proposition"]) for step in foci]


def test_parallel_pass_reassigns_a_shared_target_only_to_fill_an_unused_slot():
    routes = [_route("a", "P", "Q"), _route("b", "R", "S"), _route("c", "P", "R")]
    assert _assignments(routes, 1) == [("a", "P")]
    assert _assignments(routes, 2) == [("a", "P"), ("b", "R")]
    assert _assignments(routes, 3) == [("a", "Q"), ("b", "R"), ("c", "P")]
    # A later route already fills the pass. Preserve the original requests and order.
    routes.append(_route("d", "T", "U"))
    assert _assignments(routes, 3) == [("a", "P"), ("b", "R"), ("d", "T")]


def test_parallel_pass_follows_a_chain_and_keeps_each_routes_own_binder_names():
    shared = "∀ n : Nat, n + 0 = n"
    renamed = "∀ x : Nat, x + 0 = x"
    routes = [_route("a", shared, "Q"), _route("b", "Q", "R"), _route("c", renamed, renamed)]
    assert _assignments(routes, 3) == [("a", "Q"), ("b", "R"), ("c", renamed)]


def test_parallel_pass_never_borrows_a_checked_paused_or_refuted_target():
    checked = _route("a", "P", "checked")
    checked["obligations"][1]["lemma_id"] = "verified"
    routes = [checked, _route("b", "P"), _route("c", "Q"), {**_route("d", "R"), "status": "refuted_obligation"}]
    history = [{
        "status": "blocked",
        "focus": {"method": "key_lemma", "implication_id": "c", "proposition": "Q"},
        "route_checkpoint": {"verified": 0, "pending": 1, "stalled": 2},
    }]
    assert _assignments(routes, 3, history) == [("a", "P")]


def test_replay_does_not_carry_forward_stalls_from_unusable_proposals():
    route = {
        "implication_id": "reduction",
        "status": "awaiting_obligations",
        "obligations": [{"proposition": "A", "lemma_id": None}, {"proposition": "B", "lemma_id": None}],
    }
    unavailable = {
        "status": "proposal_failed",
        "focus": {"method": "key_lemma", "implication_id": "reduction", "proposition": "A"},
        "route_checkpoint": {"verified": 0, "pending": 2, "stalled": 1},
    }
    blocked = {
        "status": "blocked",
        "focus": {"method": "key_lemma", "implication_id": "reduction", "proposition": "B"},
        "route_checkpoint": {"verified": 0, "pending": 2, "stalled": 2},
    }

    prior_stall = {**blocked, "route_checkpoint": {"verified": 0, "pending": 2, "stalled": 1}}
    old_tail_failure = {**unavailable, "route_checkpoint": {"verified": 0, "pending": 2, "stalled": 2}}
    new_failure = {"status": "proposal_failed", "focus": unavailable["focus"], "failure_code": "timeout"}
    for history in ([unavailable, blocked], [prior_stall, old_tail_failure], [prior_stall, new_failure]):
        comparison, = lean_search_session.lane_states(history, [route], 2)
        assert comparison["stalled_checkpoints"] == 1
        assert comparison["stalled_attempts"] == 1
        next_focus, = lean_search_session.parallel_foci(history, [route], 1, 2)
        assert next_focus["proposition"] == "A"

    route["obligations"][0]["lemma_id"] = "checked"
    comparison, = lean_search_session.lane_states([unavailable, blocked], [route], 1)
    assert comparison["stalled_checkpoints"] == 0
    assert not comparison["paused"]


def test_round_plan_proposes_distinct_directions_and_excludes_refuted_routes():
    routes = [
        _route("route-a", "∀ n : Nat, n + 0 + 0 = n"),
        _route("route-b", "∀ n : Nat, n * 1 = n"),
        {**_route("route-refuted", "False"), "status": "refuted_obligation"},
    ]
    foci, plan = lean_search_session.plan_round(
        [], routes, width=2, stall_limit=2,
        known={"lemma-1": {"status": "verified"}},
        route_attempts=[{"implication_id": "route-refuted", "status": "route_refuted", "proposition": "False"}],
    )
    assert len(foci) == 2
    assert len(plan["directions"]) == 2
    assert {d["implication_id"] for d in plan["directions"]} == {"route-a", "route-b"}
    assert all(d["method"] and d["target_obligation"] for d in plan["directions"])
    assert plan["excluded_refuted_routes"] == ["route-refuted"]
    assert plan["reusable_lemmas"] == ["lemma-1"]
    assert plan["upstream_replans"] == []


def test_round_plan_assigns_counterexample_triage_before_proving_expensive_candidates():
    expensive = _route("route-expensive", "False", "∀ n : Nat, n + 0 = n")
    unrelated = _route("route-ok", "∀ n : Nat, n + 0 + 0 = n")
    foci, plan = lean_search_session.plan_round(
        [], [expensive, unrelated], width=2, stall_limit=2,
        refutation_for=lambda prop: f"_root_.Not (\n{prop}\n)",
    )
    by_id = {d["implication_id"]: d for d in plan["directions"]}
    assert by_id["route-expensive"]["triage"] == "counterexample_check"
    assert by_id["route-expensive"]["counterexample_target"] == "_root_.Not (\nFalse\n)"
    assert by_id["route-ok"]["triage"] == "prove"
    expensive_focus = next(f for f in foci if f["implication_id"] == "route-expensive")
    assert expensive_focus["triage"] == "counterexample_check"

    # A timeout during counterexample triage leaves the route unrefuted and plan unchanged.
    timeout_history = [{
        "round": 1, "status": "proposal_failed", "failure_code": "timeout",
        "focus": expensive_focus,
    }]
    _, plan_after_timeout = lean_search_session.plan_round(
        timeout_history, [expensive, unrelated], width=2, stall_limit=2,
        refutation_for=lambda prop: f"_root_.Not (\n{prop}\n)",
    )
    assert plan_after_timeout["directions"] == plan["directions"]
    assert plan_after_timeout["excluded_refuted_routes"] == []

    # An unverified blocked objection does not mark the route refuted or increment stalls,
    # and allows the next round to proceed to proving.
    objection_history = [{
        "round": 1, "status": "blocked", "reason": "No witness found in bounded check.",
        "focus": expensive_focus,
        "route_checkpoint": {"verified": 0, "pending": 2, "stalled": 0},
    }]
    _, plan_after_objection = lean_search_session.plan_round(
        objection_history, [expensive, unrelated], width=2, stall_limit=1,
        refutation_for=lambda prop: f"_root_.Not (\n{prop}\n)",
    )
    by_id_after = {d["implication_id"]: d for d in plan_after_objection["directions"]}
    assert by_id_after["route-expensive"]["triage"] == "prove"
    assert plan_after_objection["excluded_refuted_routes"] == []


def test_shared_faulty_reduction_produces_one_upstream_replan_and_adapter_fault_keeps_plan():
    faulty = {
        "implication_id": "route-faulty",
        "status": "awaiting_obligations",
        "obligations": [
            {"proposition": "O0", "lemma_id": "lemma-verified"},
            {"proposition": "O1", "lemma_id": None},
            {"proposition": "O2", "lemma_id": None},
        ],
    }
    known = {"lemma-verified": {"status": "verified"}}
    stalled_history = [
        {"round": 1, "status": "blocked", "focus": {"method": "key_lemma", "implication_id": "route-faulty", "proposition": "O1"}},
        {"round": 2, "status": "blocked", "focus": {"method": "key_lemma", "implication_id": "route-faulty", "proposition": "O2"}},
    ]
    replans = lean_search_session.diagnose_upstream_stalls(stalled_history, [faulty], known=known)
    assert len(replans) == 1
    assert replans[0]["faulty_implication_id"] == "route-faulty"
    assert replans[0]["failed_obligations"] == ["O1", "O2"]
    assert replans[0]["preserved_lemmas"] == ["lemma-verified"]

    foci, plan = lean_search_session.plan_round(stalled_history, [faulty], width=2, stall_limit=2, known=known)
    assert len(foci) == 1
    assert foci[0] == {"method": "alternative_route", "implication_id": "route-faulty"}
    assert len(plan["upstream_replans"]) == 1
    assert plan["directions"][0]["triage"] == "upstream_replan"
    assert plan["directions"][0]["prerequisites"] == ["lemma-verified"]

    # Adapter-only faults leave the proof plan unchanged and trigger zero upstream replans.
    adapter_faults = [
        {"round": 1, "status": "proposal_failed", "failure_code": "timeout",
         "focus": {"method": "key_lemma", "implication_id": "route-faulty", "proposition": "O1"}},
        {"round": 2, "status": "proposal_failed", "failure_code": "timeout",
         "focus": {"method": "key_lemma", "implication_id": "route-faulty", "proposition": "O2"}},
    ]
    _, baseline_plan = lean_search_session.plan_round([], [faulty], width=2, stall_limit=2, known=known)
    _, after_adapter = lean_search_session.plan_round(adapter_faults, [faulty], width=2, stall_limit=2, known=known)
    assert after_adapter["upstream_replans"] == []
    assert after_adapter["directions"] == baseline_plan["directions"]

    summary = lean_search_session.summarize_round(
        after_adapter, [faulty], [faulty], adapter_faults, known=known,
    )
    assert summary["plan_change_reason"] == "adapter_fault_unchanged"
    assert summary["preserved_lemmas"] == ["lemma-verified"]
