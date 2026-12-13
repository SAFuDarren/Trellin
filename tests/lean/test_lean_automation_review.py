# SPDX-License-Identifier: Apache-2.0
"""Review and run the exact Automation policies stored for a public synthetic claim (#94)."""

import json
import os
import sys
from types import ModuleType

import pytest

from research_multiplier import general_lean
from research_multiplier.model_adapters import AdapterReply, ModelCapabilities
from research_multiplier.policy import lean_budget
from research_multiplier.storage import paths
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import intake, lean_workflow, research_progress, workbench_sections
from research_multiplier.workflows import workbench_automation as automation
from tests._native_db import disposable_project_logins

pytestmark = pytest.mark.lean
ACTOR = "Automation fixture"
REASON = "Reviewed this synthetic proposal."


@pytest.fixture
def confirmed_statement(tmp_path, monkeypatch, request):
    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith(("RM_", "RESEARCH_MULTIPLIER_LEAN_AUTHOR_")):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)
            proposition = getattr(request, "param", "True")
            target = json.dumps({
                "title": "Automation fixture", "domain": "lean-core", "sensitivity": "public",
                "statement": proposition, "formal": {"lean": {"proposition": proposition}},
            }).encode()
            with Store() as store:
                preview = intake.preview_target(store, target)
                frozen = intake.freeze_target(store, target, preview["target_sha256"], ACTOR, REASON)
                draft = intake.draft(store, b'{"items":[]}', target_id=frozen["id"])
                intake.confirm(store, draft["id"], draft["intake_sha256"], {}, ACTOR, REASON)
                packet = intake.target(store, frozen["id"])
            statement = general_lean.propose(packet["packet_id"])
            lean_workflow.confirm(statement["id"], statement["version"], statement["statement_sha256"], ACTOR, REASON)
            yield packet, statement["id"]


def _write(action, document):
    with Store() as store:
        return store.transaction("human", lambda: action(store, document))


def _approve(claim_id, template, monkeypatch):
    proposal = _write(automation.propose, {"claim_id": str(claim_id), "template": template})
    identifier = proposal["policy_id"]
    assert proposal["template"] == template
    assert not proposal["approved"] and proposal["state"] == "awaiting_approval"
    assert proposal["model_rounds"] == proposal["budget_seconds"] == proposal["max_rounds"] == 0
    with Store() as store:
        policies = workbench_sections.progress(store)["policies"]
        saved, = [row for row in policies if str(row["id"]) == identifier]
        assert saved["approved_at"] is None and saved["policy_sha256"] == proposal["fingerprint"]
        assert saved["policy"]["actions"] == []
        assert ("lean" in saved["policy"]) == (template == "lean-reuse")
        assert automation.review(store, identifier) == proposal
    approval = {"policy_id": identifier, "fingerprint": proposal["fingerprint"], "reason": REASON}
    with pytest.raises(automation.AutomationError, match="stale"):
        _write(automation.approve, {**approval, "fingerprint": "0" * 64})
    pending = _run(monkeypatch, identifier)
    assert not pending["lean_runs"] and not pending["observations"]
    approved = _write(automation.approve, approval)
    assert approved["approved"] and approved["template"] == template
    assert approved["fingerprint"] == proposal["fingerprint"]
    assert _write(automation.approve, approval) == approved
    return identifier


def _run(monkeypatch, identifier):
    with monkeypatch.context() as worker:
        worker.delenv("RM_HUMAN_DSN")
        cycle = research_progress.advance_cycle("combined", 1, [identifier])
    assert not cycle["errors"]
    return cycle


def test_review_and_run_both_automation_templates(confirmed_statement, monkeypatch):
    packet, statement_id = confirmed_statement
    lean = _approve(packet["claim_id"], "lean-reuse", monkeypatch)
    run, = _run(monkeypatch, lean)["lean_runs"]
    assert run["status"] == "awaiting_evidence_review"
    assert lean_budget.inspect(statement_id)["reserved_calls"] == 0
    with Store() as store:
        assert automation.review(store, lean)["state"] == "waiting_review"
    _write(automation.stop, {"policy_id": lean, "reason": REASON})
    assert not _run(monkeypatch, lean)["lean_runs"]

    with Store() as store:
        workbench_sections.review(store, run["evidence_id"], "approve", ACTOR, REASON)
    observe = _approve(packet["claim_id"], "observe", monkeypatch)
    cycle = _run(monkeypatch, observe)
    assert cycle["observations"] == 1 and not cycle["lean_runs"]
    with Store() as store:
        assert automation.review(store, observe)["state"] == "resolved"
    _write(automation.stop, {"policy_id": observe, "reason": REASON})
    assert _run(monkeypatch, observe)["observations"] == 0

    with Store() as store:
        for identifier, template in ((lean, "lean-reuse"), (observe, "observe")):
            reopened = automation.review(store, identifier)
            assert reopened["stopped"] and reopened["state"] == "stopped"
            assert reopened["template"] == template
    history = research_progress.status(lean)
    assert len(history["lean_passes"]) == 1
    assert history["status"]["lean_run"]["evidence_id"] == run["evidence_id"]
    observation, = research_progress.status(observe)["observations"]
    assert str(observation["evidence_id"]) == run["evidence_id"]


def test_review_single_route_model_allowance_without_running(confirmed_statement):
    packet, statement_id = confirmed_statement
    saved = research_progress.propose({
        "packet_id": packet["packet_id"], "lean_statement_id": statement_id,
        "metric": "exact-closure", "actions": ["lean"], "lean_model_rounds": 2,
    })
    with Store() as store:
        proposal = automation.review(store, saved["id"])
    assert proposal["fingerprint"] == saved["policy_sha256"] and not proposal["approved"]
    assert proposal["model_rounds"] == 2
    assert proposal["template"] == "lean-reuse"
    assert lean_budget.inspect(statement_id)["reserved_calls"] == 0


@pytest.mark.parametrize("confirmed_statement", ["∀ n : Nat, ((n + 0 + 0 = n) ∨ (n * 1 = n))"], indirect=True)
def test_pause_after_job_creation_fences_single_route_budget(confirmed_statement, monkeypatch):
    packet, statement_id = confirmed_statement
    calls = []

    class Fixture:
        capabilities = ModelCapabilities(output_token_limit_enforced=True)

        def complete(self, request):
            calls.append(request["model_id"])
            return AdapterReply(text=json.dumps({"action": "blocked", "reason": "Fixture only."}),
                                model_id=request["model_id"])

    module = ModuleType("pause_fixture_adapter")
    module.factory = lambda _: Fixture()
    monkeypatch.setitem(sys.modules, module.__name__, module)
    for key, value in {"PROVIDER": "pause-fixture", "MODEL": "fixture", "FAMILY": "fixture",
                       "ADAPTER": "pause_fixture_adapter:factory"}.items():
        monkeypatch.setenv("RESEARCH_MULTIPLIER_LEAN_AUTHOR_" + key, value)
    rule = research_progress.propose({
        "packet_id": packet["packet_id"], "lean_statement_id": statement_id,
        "metric": "exact-closure", "actions": ["lean"], "lean_model_rounds": 1,
    })
    decision = {"policy_id": str(rule["id"]), "fingerprint": rule["policy_sha256"], "reason": REASON}
    _write(automation.approve, decision)
    reserve = lean_budget.claim
    with Store() as human, monkeypatch.context() as worker:
        human.query("human", "SELECT 1")

        def pause_before_reservation(*args, **kwargs):
            human.query("human", "SELECT rm.set_research_progress_paused(%s,%s,0,true,%s)",
                        rule["id"], rule["policy_sha256"], REASON)
            return reserve(*args, **kwargs)

        worker.setattr(lean_budget, "claim", pause_before_reservation)
        worker.delenv("RM_HUMAN_DSN")
        cycle = research_progress.advance_cycle("combined", 1, [rule["id"]], lean_search_strategy="ranked")
    assert not cycle["errors"] and not calls
    assert lean_budget.inspect(statement_id)["reserved_calls"] == 0
    _write(automation.set_paused, {**decision, "revision": 1, "paused": False})
    resumed = research_progress.advance_cycle("combined", 1, [rule["id"]], lean_search_strategy="ranked")
    assert not resumed["errors"] and len(calls) == 1
    assert lean_budget.inspect(statement_id)["reserved_calls"] == 1
