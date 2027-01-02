# SPDX-License-Identifier: Apache-2.0

import json
import os
import sys
from types import ModuleType

import pytest

from research_multiplier import general_lean
from research_multiplier.model_adapters import AdapterReply, ModelCapabilities
from research_multiplier.models.model_errors import ModelFailure
from research_multiplier.policy import lean_budget
from research_multiplier.storage import paths
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import intake, lean_workflow, research_progress
from tests._native_db import disposable_project_logins


pytestmark = pytest.mark.lean


class RouteAdapter:
    capabilities = ModelCapabilities(output_token_limit_enforced=True)

    def complete(self, request):
        candidate = json.loads(request["messages"][1]["content"])
        proposition = candidate["search_focus"]["proposition"]
        if "* 1" in proposition:
            result = {"action": "blocked", "reason": "No proof for this obligation."}
        elif candidate["round"] <= 2:
            raise ModelFailure("timeout", "Fixture provider timed out.", retryable=True)
        else:
            result = {"action": "lemma", "proposition": proposition,
                      "proof": {"intro": {"count": 1, "body": {"rfl": True}}}}
        return AdapterReply(text=json.dumps(result), model_id=request["model_id"])


def _approved_parallel_search():
    proposition = "∀ n : Nat, ((n + 0 + 0 = n) ∨ (n * 1 = n))"
    target = json.dumps({
        "title": "Two arithmetic proof routes", "domain": "lean-core", "sensitivity": "public",
        "statement": proposition, "formal": {"lean": {"proposition": proposition}},
    }).encode()
    actor, reason = "Regression test", "Reviewed the exact public fixture."
    with Store() as store:
        preview = intake.preview_target(store, target)
        frozen = intake.freeze_target(store, target, preview["target_sha256"], actor, reason)
        draft = intake.draft(store, b'{"items":[]}', target_id=frozen["id"])
        intake.confirm(store, draft["id"], draft["intake_sha256"], {}, actor, reason)
        packet = intake.target(store, frozen["id"])
    statement = general_lean.propose(packet["packet_id"])
    lean_workflow.confirm(statement["id"], statement["version"], statement["statement_sha256"], actor, reason)
    policy = research_progress.propose({
        "actions": ["lean"], "metric": "exact-closure", "packet_id": packet["packet_id"],
        "lean_statement_id": str(statement["id"]), "lean_model_rounds": 4, "lean_route_parallelism": 2,
        "lean_route_stall_limit": 1,
    })
    research_progress.approve(policy["id"], policy["policy_sha256"], actor, reason)
    return statement["id"], policy["id"]


def test_provider_failure_does_not_pause_signed_lean_route(tmp_path, monkeypatch):
    module_name = "route_stall_fixture_adapter"
    module = ModuleType(module_name)
    module.factory = lambda _: RouteAdapter()
    monkeypatch.setitem(sys.modules, module_name, module)
    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith(("RM_", "RESEARCH_MULTIPLIER_LEAN_AUTHOR_")):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        prefix = "RESEARCH_MULTIPLIER_LEAN_AUTHOR_"
        for name, value in {
            "PROVIDER": "route-fixture", "MODEL": "route-fixture", "FAMILY": "route-fixture",
            "ADAPTER": f"{module_name}:factory",
        }.items():
            monkeypatch.setenv(prefix + name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)
            statement, policy = _approved_parallel_search()
            with monkeypatch.context() as worker:
                worker.delenv("RM_HUMAN_DSN")
                first = research_progress.advance_cycle("combined", 1, [policy], 2)
                assert not first["errors"]
                run, = first["lean_runs"]
                failure, = [step for step in run["rounds"] if step["status"] == "proposal_failed"]
                stalled, = [step for step in run["rounds"] if step["status"] == "blocked"]
                assert "route_checkpoint" not in failure
                assert {lane["implication_id"] for lane in run["route_lanes"] if lane["paused"]} == {
                    stalled["focus"]["implication_id"],
                }
                assert len(run["round_plan"]["directions"]) == 2
                assert run["round_summary"]["planned_directions"] == 2
                second = research_progress.advance_cycle("combined", 1, [policy], 2)
                assert not second["errors"]
            recovered, = second["lean_runs"]
            assert recovered["status"] == "awaiting_evidence_review"
            assert recovered["evidence_id"]
            assert recovered["round_summary"]["plan_change_reason"] == "goal_closed"
            budget = lean_budget.inspect(statement)
            assert budget["reserved_calls"] == 3
            assert budget["outcomes"]["failed"] == 1


def _run_fixture_workspace(tmp_path, monkeypatch, adapter_factory, proposition, *, rounds=6, parallelism=2, stall_limit=2, setup=None):
    module_name = f"route_plan_adapter_{abs(hash((tmp_path, proposition))) % 100000}"
    module = ModuleType(module_name)
    module.factory = adapter_factory
    monkeypatch.setitem(sys.modules, module_name, module)
    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith(("RM_", "RESEARCH_MULTIPLIER_LEAN_AUTHOR_")):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        prefix = "RESEARCH_MULTIPLIER_LEAN_AUTHOR_"
        for name, value in {
            "PROVIDER": "route-fixture", "MODEL": "route-fixture", "FAMILY": "route-fixture",
            "ADAPTER": f"{module_name}:factory",
        }.items():
            monkeypatch.setenv(prefix + name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)
            target = json.dumps({
                "title": "Planned parallel proof fixture", "domain": "lean-core", "sensitivity": "public",
                "statement": proposition, "formal": {"lean": {"proposition": proposition}},
            }).encode()
            actor, reason = "Regression test", "Reviewed the exact public fixture."
            with Store() as store:
                preview = intake.preview_target(store, target)
                frozen = intake.freeze_target(store, target, preview["target_sha256"], actor, reason)
                draft = intake.draft(store, b'{"items":[]}', target_id=frozen["id"])
                intake.confirm(store, draft["id"], draft["intake_sha256"], {}, actor, reason)
                packet = intake.target(store, frozen["id"])
            statement = general_lean.propose(packet["packet_id"])
            lean_workflow.confirm(statement["id"], statement["version"], statement["statement_sha256"], actor, reason)
            extra = setup(statement["id"]) if setup else None
            policy = research_progress.propose({
                "actions": ["lean"], "metric": "exact-closure", "packet_id": packet["packet_id"],
                "lean_statement_id": str(statement["id"]), "lean_model_rounds": rounds,
                "lean_route_parallelism": parallelism, "lean_route_stall_limit": stall_limit,
            })
            research_progress.approve(policy["id"], policy["policy_sha256"], actor, reason)
            yield workspace, statement["id"], policy["id"], extra


def test_parallel_planning_records_distinct_directions_and_round_summary(tmp_path, monkeypatch):
    class TwoDirectionAdapter:
        capabilities = ModelCapabilities(output_token_limit_enforced=True)

        def complete(self, request):
            task = json.loads(request["messages"][1]["content"])
            prop = task["search_focus"]["proposition"]
            if "* 1" in prop:
                result = {"action": "blocked", "reason": "Deferred for comparison."}
            else:
                result = {"action": "lemma", "proposition": prop,
                          "proof": {"intro": {"count": 1, "body": {"rfl": True}}}}
            return AdapterReply(text=json.dumps(result), model_id=request["model_id"])

    proposition = "∀ n : Nat, ((n + 0 + 0 = n) ∨ (n * 1 = n))"
    for workspace, _statement_id, policy_id, _ in _run_fixture_workspace(
        tmp_path, monkeypatch, lambda _: TwoDirectionAdapter(), proposition, rounds=4, parallelism=2, stall_limit=2,
    ):
        with monkeypatch.context() as worker:
            worker.delenv("RM_HUMAN_DSN")
            cycle = research_progress.advance_cycle("combined", 1, [policy_id], 2)
        assert not cycle["errors"]
        run, = cycle["lean_runs"]
        assert run["status"] == "awaiting_evidence_review"
        plan = run["round_plan"]
        summary = run["round_summary"]
        assert len(plan["directions"]) == 2
        assert len({d["implication_id"] for d in plan["directions"]}) == 2
        assert len({d["target_obligation"] for d in plan["directions"]}) == 2
        assert all(d["method"] for d in plan["directions"])
        assert summary["planned_directions"] == 2
        assert summary["plan_change_reason"] == "goal_closed"
        assert summary["checked"]
        archived = json.loads((workspace / "objects" / run["record"]["sha256"]).read_bytes())
        assert archived["round_plan"] == plan
        assert archived["round_summary"] == summary


def test_bounded_counterexample_triage_refutes_exact_route_and_ignores_timeout(tmp_path, monkeypatch):
    from research_multiplier.proof import lean_reductions

    calls = []

    class CounterexampleTriageAdapter:
        capabilities = ModelCapabilities(output_token_limit_enforced=True)

        def complete(self, request):
            task = json.loads(request["messages"][1]["content"])
            focus = task["search_focus"]
            calls.append(focus)
            if focus.get("triage") == "counterexample_check":
                if len([c for c in calls if c.get("triage") == "counterexample_check"]) == 1:
                    raise ModelFailure("timeout", "Transient timeout during counterexample triage.", retryable=True)
                result = {
                    "action": "lemma",
                    "proposition": focus["counterexample_proposition"],
                    "proof": {"intro": {"count": 1, "body": {"use": 0}}},
                }
            elif focus["proposition"] == "∀ n : Nat, n + 0 + 0 = n":
                # Leave the unrelated route open on pass 1 and pass 2 so the main goal stays open,
                # proving the refuted route stays excluded while the unrelated route continues.
                result = {"action": "blocked", "reason": "Still exploring unrelated branch."}
            else:
                result = {"action": "blocked", "reason": "Unverified objection."}
            return AdapterReply(text=json.dumps(result), model_id=request["model_id"])

    proposition = "∀ n : Nat, (False ∨ (n + 0 + 0 = n))"

    def seed_expensive_false_route(statement_id):
        # Register a 2-obligation candidate reduction containing False + a second obligation,
        # and an unrelated 1-obligation open route.
        res = lean_reductions.reductions(statement_id, document={
            "format_version": 1,
            "obligations": ["False", "∀ n : Nat, n + 0 = n"],
            "proof": {"intro": {"count": 3, "body": {"left": {"use": 0}}}},
        })
        false_route = res["reductions"][0]["implication_id"]
        res2 = lean_reductions.reductions(statement_id, document={
            "format_version": 1,
            "obligations": ["∀ n : Nat, n + 0 + 0 = n"],
            "proof": {"intro": {"count": 2, "body": {"right": {"apply": [{"use": 0}, {"use": 1}]}}}},
        })
        open_route = next(r["implication_id"] for r in res2["reductions"] if r["implication_id"] != false_route)
        return {"false_route": false_route, "open_route": open_route}

    for _workspace, _statement_id, policy_id, seeded in _run_fixture_workspace(
        tmp_path, monkeypatch, lambda _: CounterexampleTriageAdapter(), proposition,
        rounds=6, parallelism=2, stall_limit=3, setup=seed_expensive_false_route,
    ):
        with monkeypatch.context() as worker:
            worker.delenv("RM_HUMAN_DSN")
            # Pass 1: counterexample triage times out -> route is NOT refuted and stays in plan.
            first = research_progress.advance_cycle("combined", 1, [policy_id], 2)
            assert not first["errors"]
            run1, = first["lean_runs"]
            assert run1["status"] == "search_continues"
            by_id1 = {d["implication_id"]: d for d in run1["round_plan"]["directions"]}
            assert by_id1[seeded["false_route"]]["triage"] == "counterexample_check"
            assert seeded["false_route"] not in run1["round_summary"]["refuted_routes"]

            # Pass 2: Lean verifies _root_.Not (False) -> exact route refuted, goal stays open.
            second = research_progress.advance_cycle("combined", 1, [policy_id], 2)
            assert not second["errors"]
            run2, = second["lean_runs"]
            assert run2["status"] == "search_continues"
            assert seeded["false_route"] in run2["round_summary"]["refuted_routes"]
            assert run2["round_summary"]["plan_change_reason"] == "route_refuted"

            # Pass 3: refuted route stays OUT of the next plan under the same versions; unrelated route continues.
            third = research_progress.advance_cycle("combined", 1, [policy_id], 2)
            assert not third["errors"]
            run3, = third["lean_runs"]
            assert seeded["false_route"] in run3["round_plan"]["excluded_refuted_routes"]
            planned_ids = {d["implication_id"] for d in run3["round_plan"]["directions"]}
            assert seeded["false_route"] not in planned_ids
            assert seeded["open_route"] in planned_ids


def test_shared_faulty_reduction_produces_one_upstream_replan_and_keeps_reusable_lemma(tmp_path, monkeypatch):
    from research_multiplier import local_lemmas
    from research_multiplier.proof import lean_reductions

    class ReplanAdapter:
        capabilities = ModelCapabilities(output_token_limit_enforced=True)

        def complete(self, request):
            task = json.loads(request["messages"][1]["content"])
            focus = task["search_focus"]
            if focus.get("triage") == "counterexample_check":
                result = {"action": "blocked", "reason": "No counterexample found."}
            elif focus.get("method") == "alternative_route":
                # Propose a clean replacement decomposition reusing the verified scope.
                result = {
                    "action": "reduction",
                    "method": "Direct arithmetic simplification",
                    "obligations": ["∀ n : Nat, n + 0 = n"],
                    "proof": {"intro": {"count": 2, "body": {"apply": [{"use": 0}, {"use": 1}]}}},
                }
            else:
                result = {"action": "blocked", "reason": "Stalled on faulty reduction obligation."}
            return AdapterReply(text=json.dumps(result), model_id=request["model_id"])

    proposition = "∀ n : Nat, n + 0 + 0 = n"

    def seed_faulty_reduction_and_verified_lemma(statement_id):
        # Independently verify a reusable local lemma first.
        reusable = local_lemmas.derive(statement_id, {
            "format_version": 1,
            "nodes": [{"name": "ReusableZero", "proposition": "0 = 0", "proof": {"rfl": True}}],
        })["lemmas"][0]
        # Register a 3-obligation reduction: [0 = 0 (already verified!), O1, O2]
        res = lean_reductions.reductions(statement_id, document={
            "format_version": 1,
            "obligations": ["0 = 0", "∀ n : Nat, n + 0 + 0 + 0 = n", "∀ n : Nat, n * 1 = n"],
            "proof": {"intro": {"count": 4, "body": {"apply": [{"use": 1}, {"use": 3}]}}},
        })
        return {"reusable_id": str(reusable["id"]), "faulty_id": res["reductions"][0]["implication_id"]}

    for _workspace, statement_id, policy_id, seeded in _run_fixture_workspace(
        tmp_path, monkeypatch, lambda _: ReplanAdapter(), proposition,
        rounds=8, parallelism=2, stall_limit=3, setup=seed_faulty_reduction_and_verified_lemma,
    ):
        with monkeypatch.context() as worker:
            worker.delenv("RM_HUMAN_DSN")
            # Pass 1: counterexample triage on O1 returns blocked (no witness, not refuted).
            # Pass 2: prove O1 stalls; Pass 3: counterexample triage on O2 returns blocked;
            # Pass 4: prove O2 stalls -> both unresolved obligations on faulty_id have now stalled.
            # Pass 5: planner diagnoses shared faulty reduction and emits ONE upstream replan!
            replan_run = None
            for _ in range(6):
                cycle = research_progress.advance_cycle("combined", 1, [policy_id], 2)
                assert not cycle["errors"]
                run, = cycle["lean_runs"]
                if run.get("round_plan", {}).get("upstream_replans"):
                    replan_run = run
                    break
            assert replan_run is not None
            assert len(replan_run["round_plan"]["upstream_replans"]) == 1
            replan_entry = replan_run["round_plan"]["upstream_replans"][0]
            assert replan_entry["faulty_implication_id"] == seeded["faulty_id"]
            assert seeded["reusable_id"] in replan_entry["preserved_lemmas"]
            assert any(step.get("status") == "route_checked" for step in replan_run["rounds"])
        # Confirm the independently verified lemma stays verified and reusable.
        with Store() as store:
            lemmas = {str(row["id"]): row for row in local_lemmas._rows(store, statement_id)}
        assert lemmas[seeded["reusable_id"]]["status"] == "verified"
