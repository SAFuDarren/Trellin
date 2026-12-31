"""Offline tests for Personal Agent multi-stage coordination (#116)."""

import pytest

from research_multiplier.storage import paths
from research_multiplier.workflows import (
    workbench_coordinator,
    workbench_notifications,
    workbench_preferences,
)


def _setup(tmp_path, monkeypatch, name="ws-coord"):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    ws = tmp_path / name
    paths.initialize_workspace(ws)
    return (
        ws,
        workbench_coordinator.PersonalCoordinator(ws),
        workbench_preferences.WorkingPreferences(ws),
        workbench_notifications.ResearchNotifications(ws),
    )


def test_two_agent_multi_stage_directive_with_preferences_recovery_approval_and_notification(tmp_path, monkeypatch):
    _ws, coord, prefs, notifs = _setup(tmp_path, monkeypatch, "ws-main")
    ws_other = tmp_path / "ws-other"
    paths.initialize_workspace(ws_other)
    coord_other = workbench_coordinator.PersonalCoordinator(ws_other)

    # Seed a #115 project working preference so the coordinator applies it
    prefs.save(
        {
            "scope": "project",
            "category": "evidence",
            "title": "Verify counterexamples first",
            "instruction": "Always test small finite counterexamples before proving.",
        }
    )

    agents = [
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "name": "Lean Prover",
            "description": "Formal proof builder in Lean.",
            "instructions": "Prove lemmas cleanly.",
        },
        {
            "id": "22222222-2222-4222-8222-222222222222",
            "name": "Independent Reviewer",
            "description": "Reviews proofs and audits evidence.",
            "instructions": "Check assumptions and receipts.",
        },
    ]
    thread_id = "33333333-3333-4333-8333-333333333333"
    claim_id = "44444444-4444-4444-8444-444444444444"

    created = coord.create_plan(
        {
            "directive": "Prove the stability lemma in Lean and run an independent review.",
            "thread_id": thread_id,
            "claim_id": claim_id,
            "claim_title": "Stability lemma",
        },
        agents=agents,
        preferences_store=prefs,
    )["plan"]

    assert created["status"] == "awaiting_approval"
    assert len(created["steps"]) == 2
    assert created["steps"][0]["assigned_agent_name"] == "Lean Prover"
    assert created["steps"][1]["assigned_agent_name"] == "Independent Reviewer"
    assert created["steps"][1]["depends_on"] == [created["steps"][0]["id"]]
    assert created["steps"][1]["status"] == "waiting_dependency"
    assert any(p["title"] == "Verify counterexamples first" for p in created["applied_preferences"])

    # Approve plan -> step 1 starts running, step 2 waits on dependency
    approved = coord.approve({"plan_id": created["id"], "revision": 1})["plan"]
    assert approved["status"] == "running"
    assert approved["steps"][0]["status"] == "running"
    assert approved["steps"][1]["status"] == "waiting_dependency"

    # Simulate recoverable failure on step 1 -> attention needed + #114 notification linked
    failed = coord.update_step(
        {
            "plan_id": created["id"],
            "step_id": "step-1",
            "action": "fail",
            "revision": approved["revision"],
            "error_message": "Lean tactic timed out on subgoal 2",
        },
        notifications_store=notifs,
    )["plan"]
    assert failed["status"] == "attention_needed"
    assert failed["steps"][0]["status"] == "failed"
    assert "Blocked by" in failed["steps"][1]["waiting_reason"]
    assert len(failed["linked_notification_ids"]) == 1

    # Retry step 1 -> recovers cleanly
    retried = coord.update_step(
        {"plan_id": created["id"], "step_id": "step-1", "action": "retry", "revision": failed["revision"]}
    )["plan"]
    assert retried["status"] == "running"
    assert retried["steps"][0]["status"] == "running"
    assert retried["steps"][0]["attempt_count"] >= 2

    # Complete step 1 -> unlocks step 2 which requires explicit review gate approval
    step1_done = coord.update_step(
        {
            "plan_id": created["id"],
            "step_id": "step-1",
            "action": "complete",
            "revision": retried["revision"],
            "result_summary": "Verified Stability.main in Lean with 0 sorry.",
            "result_href": f"#claims/{claim_id}",
        }
    )["plan"]
    assert step1_done["status"] == "awaiting_approval"
    assert step1_done["steps"][1]["status"] == "needs_approval"

    # Approve step 2 and complete it -> plan completed + #114 completion notification linked
    step2_go = coord.approve({"plan_id": created["id"], "step_id": "step-2", "revision": step1_done["revision"]})[
        "plan"
    ]
    assert step2_go["steps"][1]["status"] == "running"

    done = coord.update_step(
        {
            "plan_id": created["id"],
            "step_id": "step-2",
            "action": "complete",
            "revision": step2_go["revision"],
            "result_summary": "Independent review approved all proof receipts.",
            "result_href": f"#claims/{claim_id}",
        },
        notifications_store=notifs,
    )["plan"]
    assert done["status"] == "completed"
    assert done["next_action"] == "reopen_results"
    assert len(done["linked_notification_ids"]) == 2
    assert any(r["kind"] == "plan_completed" and r["href"] == f"#claims/{claim_id}" for r in done["reports"])

    # Workspace isolation: separate workspace never sees this plan
    assert coord_other.list_plans()["plans"] == []


def test_ambiguous_directive_clarification_cancellation_and_conflict(tmp_path, monkeypatch):
    _ws, coord, _prefs, _notifs = _setup(tmp_path, monkeypatch, "ws-ambig")
    plan = coord.create_plan({"directive": "Check this stuff"})["plan"]
    assert len(plan["clarifications"]) == 1
    assert plan["clarifications"][0]["resolved"] is False

    answered = coord.approve(
        {
            "plan_id": plan["id"],
            "revision": plan["revision"],
            "clarification_answers": {"clarify-scope": "Bound to lemma 3 convergence rate."},
        }
    )["plan"]
    assert answered["clarifications"][0]["resolved"] is True
    assert answered["clarifications"][0]["answer"] == "Bound to lemma 3 convergence rate."

    with pytest.raises(workbench_coordinator.CoordinatorError, match="coordinator.conflict"):
        coord.update_step({"plan_id": plan["id"], "step_id": "step-1", "action": "cancel", "revision": 99})

    cancelled = coord.update_step(
        {"plan_id": plan["id"], "step_id": "step-1", "action": "cancel", "revision": answered["revision"]}
    )["plan"]
    assert cancelled["steps"][0]["status"] == "cancelled"
