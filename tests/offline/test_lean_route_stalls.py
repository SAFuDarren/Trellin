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
