# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for verification-gated multi-route research task dispatch (#365)."""

from __future__ import annotations

import pytest

from research_multiplier.cli import build_parser
from research_multiplier.workflows import research_dispatch as rd


pytestmark = pytest.mark.offline

DIGEST_A = "a" * 64
DIGEST_B = "b" * 64
UUID_1 = "11111111-1111-4111-8111-111111111111"
UUID_2 = "22222222-2222-4222-8222-222222222222"
UUID_3 = "33333333-3333-4333-8333-333333333333"
UUID_4 = "44444444-4444-4444-8444-444444444444"


def _sample_plan() -> dict:
    return {
        "verifier_kind": "lean-core",
        "permitted_providers": ["recorded-fixture"],
        "permitted_tools": ["lean_check", "read_basis"],
        "max_model_calls": 6,
        "max_parallel": 2,
        "max_attempts_per_task": 3,
        "routes": [
            {"route_key": "route_a", "title": "Direct candidate route", "strategy": "counterexample-first"},
            {"route_key": "route_b", "title": "Lemma decomposition route", "strategy": "lemma-first"},
        ],
        "tasks": [
            {
                "task_key": "a_candidate",
                "route_key": "route_a",
                "role": "refuter",
                "required_capability": "lean.refute",
                "target_kind": "counterexample",
                "target_proposition": "∀ n : Nat, n = n + 1",
                "expected_artifact": "lean_counterexample",
                "verification_rule": "lean_counterexample",
            },
            {
                "task_key": "b_lemma",
                "route_key": "route_b",
                "role": "prover",
                "required_capability": "lean.prove",
                "target_kind": "lemma",
                "target_proposition": "True",
                "expected_artifact": "lean_local_lemma",
                "verification_rule": "lean_local_lemma",
            },
            {
                "task_key": "b_down_1",
                "route_key": "route_b",
                "role": "prover",
                "required_capability": "lean.prove",
                "target_kind": "lemma",
                "target_proposition": "True ∧ True",
                "depends_on": ["b_lemma"],
            },
        ],
    }


def test_validate_plan_accepts_dag_and_rejects_cycles_and_escalations():
    clean = rd.validate_plan(_sample_plan())
    assert len(clean["routes"]) == 2
    assert len(clean["tasks"]) == 3

    cyclic = _sample_plan()
    cyclic["tasks"][1]["depends_on"] = ["b_down_1"]
    with pytest.raises(rd.DispatchError, match="cycle"):
        rd.validate_plan(cyclic)

    escalated_provider = _sample_plan()
    escalated_provider["tasks"][1]["permitted_providers"] = ["unapproved-cloud"]
    with pytest.raises(rd.DispatchError, match="permitted_providers"):
        rd.validate_plan(escalated_provider)

    escalated_tool = _sample_plan()
    escalated_tool["tasks"][1]["permitted_tools"] = ["shell_exec"]
    with pytest.raises(rd.DispatchError, match="permitted_tools"):
        rd.validate_plan(escalated_tool)


def test_enforce_dispatch_scope_blocks_out_of_scope_provider_and_tool():
    run = {
        "permitted_providers": ["recorded-fixture"],
        "permitted_tools": ["lean_check", "read_basis"],
    }
    task = {
        "task_key": "b_lemma",
        "permitted_providers": ["recorded-fixture"],
        "permitted_tools": ["read_basis"],
    }
    rd.enforce_dispatch_scope(run, task, provider="recorded-fixture", tools=["read_basis"])

    with pytest.raises(rd.DispatchScopeError, match="Provider"):
        rd.enforce_dispatch_scope(run, task, provider="unauthorized-provider", tools=["read_basis"])

    with pytest.raises(rd.DispatchScopeError, match="Tool"):
        rd.enforce_dispatch_scope(run, task, provider="recorded-fixture", tools=["shell_exec"])

    with pytest.raises(rd.DispatchScopeError, match="task scope"):
        rd.enforce_dispatch_scope(run, task, provider="recorded-fixture", tools=["lean_check"])


def test_build_worker_context_isolates_route_attempts_and_filters_restricted_shared_results():
    snapshot = {
        "run": {
            "id": UUID_1,
            "claim_id": UUID_2,
            "contract_sha256": DIGEST_A,
            "packet_id": UUID_3,
            "packet_sha256": DIGEST_B,
            "statement_id": UUID_4,
            "statement_sha256": DIGEST_A,
            "basis_version_ids": [UUID_1],
            "permitted_providers": ["recorded-fixture"],
            "permitted_tools": ["read_basis"],
        },
        "tasks": [
            {"id": UUID_1, "route_key": "route_a", "task_key": "a1"},
            {"id": UUID_2, "route_key": "route_b", "task_key": "b1"},
        ],
        "attempts": [
            {
                "id": UUID_3,
                "task_id": UUID_1,
                "generation": 1,
                "state": "released",
                "outcome": "recoverable_runtime_failure",
                "missing_prerequisite": None,
                "verification_status": None,
                "verification_reason": None,
            },
            {
                "id": UUID_4,
                "task_id": UUID_2,
                "generation": 1,
                "state": "released",
                "outcome": "missing_prerequisite",
                "missing_prerequisite": "P",
                "verification_status": None,
                "verification_reason": None,
            },
        ],
        "shared_results": [
            {
                "id": UUID_1,
                "source_route_key": "route_a",
                "proposition": "PublicLemma",
                "summary": "Public verified lemma",
                "receipt_id": UUID_3,
                "receipt_sha256": DIGEST_A,
                "lemma_id": UUID_3,
                "sensitivity": "public",
                "retracted": False,
            },
            {
                "id": UUID_2,
                "source_route_key": "route_a",
                "proposition": "RestrictedLemma",
                "summary": "Private verified lemma",
                "receipt_id": UUID_4,
                "receipt_sha256": DIGEST_B,
                "lemma_id": UUID_4,
                "sensitivity": "restricted",
                "retracted": False,
            },
            {
                "id": UUID_3,
                "source_route_key": "route_a",
                "proposition": "RetractedLemma",
                "summary": "Old lemma",
                "receipt_id": UUID_2,
                "receipt_sha256": DIGEST_A,
                "lemma_id": UUID_2,
                "sensitivity": "public",
                "retracted": True,
            },
        ],
    }
    task_b = {
        "id": UUID_2,
        "route_key": "route_b",
        "task_key": "b1",
        "permitted_providers": ["recorded-fixture"],
        "permitted_tools": ["read_basis"],
    }
    attempt = {
        "id": "55555555-5555-4555-8555-555555555555",
        "generation": 2,
        "work_item_snapshot": {"task_key": "b1"},
        "work_item_sha256": DIGEST_A,
    }

    pub_ctx = rd.build_worker_context(snapshot, task_b, attempt, provider_is_public=True)
    assert [a["attempt_id"] for a in pub_ctx["route_prior_attempts"]] == [UUID_4]
    assert [s["proposition"] for s in pub_ctx["shared_results"]] == ["PublicLemma"]

    local_ctx = rd.build_worker_context(snapshot, task_b, attempt, provider_is_public=False)
    assert [s["proposition"] for s in local_ctx["shared_results"]] == ["PublicLemma", "RestrictedLemma"]


def test_check_delivery_fidelity_rejects_weaker_target_changed_definition_and_added_premise():
    run = {"basis_version_ids": [UUID_1]}
    task = {
        "target_proposition": "∀ n : Nat, n + 0 = n",
        "requires_non_vacuity": True,
        "applicability_witness": "nat_zero_witness",
    }

    # Weaker target rejected even if proof compiles.
    assert "weaker or altered" in (rd.check_delivery_fidelity(run, task, {"target_proposition": "True"}) or "")
    # Added premise rejected.
    assert "undeclared premises" in (
        rd.check_delivery_fidelity(
            run, task, {"target_proposition": task["target_proposition"], "added_premises": ["False"]}
        )
        or ""
    )
    # Changed trusted definition digest rejected.
    assert "trusted definition" in (
        rd.check_delivery_fidelity(
            run,
            task,
            {"target_proposition": task["target_proposition"], "trusted_source_sha256": DIGEST_B},
            expected_trusted_source_sha256=DIGEST_A,
        )
        or ""
    )
    # Retired basis rejected.
    assert "retracted/withdrawn" in (
        rd.check_delivery_fidelity(
            run,
            task,
            {"target_proposition": task["target_proposition"], "basis_version_ids": [UUID_1]},
            retired_basis_ids={UUID_1},
        )
        or ""
    )
    # Missing non-vacuity witness rejected; exact witness accepted.
    assert "non-vacuity" in (
        rd.check_delivery_fidelity(run, task, {"target_proposition": task["target_proposition"]}) or ""
    )
    assert (
        rd.check_delivery_fidelity(
            run,
            task,
            {
                "target_proposition": task["target_proposition"],
                "trusted_source_sha256": DIGEST_A,
                "basis_version_ids": [UUID_1],
                "non_vacuity_witness": {"witness_name": "nat_zero_witness", "verified_example": "n=0"},
            },
            expected_trusted_source_sha256=DIGEST_A,
            retired_basis_ids=set(),
        )
        is None
    )


def test_replay_events_reproduces_coalesced_blockers_and_exact_once_unlocks():
    events = [
        {
            "seq": 1,
            "event_type": "blocker.opened",
            "blocker_id": UUID_1,
            "reason": "Need budget approval.",
            "payload": {
                "blocker_key": "budget_exhausted:run",
                "kind": "budget_exhausted",
                "goal_summary": "Main theorem",
                "affected_task_ids": [UUID_2],
                "available_actions": ["increase_budget", "stop_run"],
            },
        },
        {
            "seq": 2,
            "event_type": "blocker.coalesced",
            "blocker_id": UUID_1,
            "reason": "Need budget approval.",
            "payload": {
                "blocker_key": "budget_exhausted:run",
                "kind": "budget_exhausted",
                "repeat_count": 3,
                "affected_task_ids": [UUID_2, UUID_3],
            },
        },
        {"seq": 3, "event_type": "task.verified", "task_id": UUID_2, "payload": {}},
        {"seq": 4, "event_type": "task.unlocked", "task_id": UUID_3, "payload": {}},
        {"seq": 5, "event_type": "task.unlocked", "task_id": UUID_4, "payload": {}},
        {
            "seq": 6,
            "event_type": "route.refuted",
            "route_key": "route_a",
            "task_id": UUID_1,
            "receipt_id": UUID_4,
            "reason": "Counterexample",
            "payload": {},
        },
    ]
    replayed = rd.replay_events(events)
    assert replayed["open_blocker_count"] == 1
    assert replayed["open_blockers"][0]["repeat_count"] == 3
    assert replayed["open_blockers"][0]["affected_task_ids"] == [UUID_2, UUID_3]
    assert replayed["unlocked_counts"] == {UUID_3: 1, UUID_4: 1}
    assert "route_a" in replayed["refuted_routes"]


def test_dispatch_cli_parser_registers_all_subcommands():
    parser = build_parser()
    args = parser.parse_args(["dispatch", "list", "--status", "active"])
    assert args.command == "dispatch"
    assert args.dispatch_action == "list"
    assert args.status == "active"
