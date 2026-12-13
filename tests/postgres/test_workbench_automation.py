# SPDX-License-Identifier: Apache-2.0
"""Automation rules are proposed, approved and stopped from the workbench with the existing rule engine (#94)."""

import json
import os
from uuid import uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import formalization, intake, research_plans, workbench_sections
from research_multiplier.workflows import workbench_automation as automation
from tests._native_db import disposable_database, disposable_project_logins, project_logins
from tests.postgres.test_workbench_routes import _approved_statement

pytestmark = pytest.mark.postgres
REASON = "Reviewed the synthetic fixture."


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    with disposable_database() as dsn:
        upgrade(dsn)
        with project_logins(dsn) as logins:
            for name in tuple(os.environ):
                if name.startswith("RM_") and name != "RM_TEST_DSN":
                    monkeypatch.delenv(name)
            for name, value in logins.items():
                monkeypatch.setenv(name, value)
            monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
            project = paths.initialize_workspace(tmp_path / "project")
            with paths.use_workspace(project, strict=True):
                bind_workspace(project)
                yield project


def frozen_claim(store):
    target = {"title": "Automation fixture", "domain": "lean-core", "sensitivity": "restricted",
              "statement": "A synthetic statement.", "formal": {"lean": {"proposition": "True ∧ True"}}}
    raw = json.dumps(target).encode()
    saved = intake.freeze_target(store, raw, intake.preview_target(store, raw)["target_sha256"], "Fixture", REASON)
    notes = {"items": [{"kind": "hypothesis", "natural": "The automation premise is true.",
                        "formal": {"lean": {"proposition": "True"}}}]}
    draft = intake.draft(store, json.dumps(notes).encode(), target_id=saved["id"])
    intake.confirm(store, draft["id"], draft["intake_sha256"],
                   {"i1": {"action": "accept", "reason": REASON}}, "Fixture", REASON)
    return str(intake.target(store, saved["id"])["claim_id"])


def test_a_template_is_proposed_approved_exactly_and_stopped(workspace):
    with Store() as store:
        claim = frozen_claim(store)
        offered = {entry["id"]: entry["claims"] for entry in automation.templates(store)["templates"]}
        # Without a confirmed Lean statement only observation is available, and the reason is named.
        lean, = offered["lean-reuse"]
        observe, = offered["observe"]
        assert lean["claim_id"] == observe["claim_id"] == claim
        assert lean["missing"] == "lean_statement" and observe["missing"] is None
        assert lean["packet_id"] == observe["packet_id"] and observe["packet_sha256"]
        assert not observe["proof_available"] and observe["metric"] == "exact-closure"
        with pytest.raises(automation.AutomationError, match="unavailable_lean_statement"):
            store.transaction("human", lambda: automation.propose(store, {"claim_id": claim, "template": "lean-reuse"}))

        proposal = store.transaction("human", lambda: automation.propose(store, {"claim_id": claim, "template": "observe"}))
        assert proposal["claim_id"] == claim and proposal["template"] == "observe"
        assert not proposal["approved"] and proposal["actions"] == []
        assert proposal["packet_sha256"] == observe["packet_sha256"]
        edited = {"claim_id": claim, "template": "observe", "packet_id": observe["packet_id"], "priority": -10}
        manual = store.transaction("human", lambda: automation.propose(store, edited))
        assert manual["priority"] == -10 and manual["fingerprint"] != proposal["fingerprint"]
        assert manual["actions"] == [] and manual["budget_seconds"] == 0
        with pytest.raises(automation.AutomationError, match="unavailable_solver"):
            automation.propose(store, {**edited, "template": "proof", "max_rounds": 1, "proof_timeout_seconds": 60,
                                       "proof_max_attempts": 1, "budget_seconds": 62})
        # Proposing the same rule again returns the same proposal.
        again = store.transaction("human", lambda: automation.propose(store, {"claim_id": claim, "template": "observe"}))
        assert again["policy_id"] == proposal["policy_id"]

        with pytest.raises(automation.AutomationError, match="stale"):
            automation.approve(store, {"policy_id": proposal["policy_id"], "fingerprint": "0" * 64, "reason": REASON})
        approved = store.transaction("human", lambda: automation.approve(
            store, {"policy_id": proposal["policy_id"], "fingerprint": proposal["fingerprint"], "reason": REASON}))
        assert approved["approved"] and not approved["stopped"]

        stopped = store.transaction("human", lambda: automation.stop(
            store, {"policy_id": proposal["policy_id"], "reason": "No longer needed."}))
        assert stopped["stopped"]
        # The stopped rule keeps its record and cannot be approved again.
        with pytest.raises(automation.AutomationError, match="stopped"):
            automation.approve(store, {"policy_id": proposal["policy_id"], "fingerprint": proposal["fingerprint"],
                                       "reason": REASON})


def test_manual_lean_rule_requires_the_selected_frozen_versions(workspace):
    claim, statement = _approved_statement()
    with Store() as store:
        lean, observe = automation.templates(store)["templates"]
        choice, = lean["claims"]
        assert choice["lean_statement_id"] == statement
        assert "lean_statement_id" not in observe["claims"][0]
        document = {"claim_id": claim, "packet_id": choice["packet_id"], "lean_statement_id": statement,
                    "template": "lean-reuse", "priority": 5}
        for field in ("packet_id", "lean_statement_id"):
            with pytest.raises(automation.AutomationError, match="stale"):
                automation.propose(store, {**document, field: str(uuid4())})
        assert not workbench_sections.progress(store)["policies"]
        rule = store.transaction("human", lambda: automation.propose(store, document))
        assert rule["model_rounds"] == 0 and rule["priority"] == 5
        assert rule["lean_statement_id"] == statement and rule["packet_sha256"] == choice["packet_sha256"]
        saved, = workbench_sections.progress(store)["policies"]
        assert saved["policy"]["lean"]["statement_sha256"] == rule["lean_statement_sha256"]
        assert str(saved["packet_id"]) == rule["packet_id"] == choice["packet_id"]
        assert saved["contract_sha256"] == rule["contract_sha256"]
        assert saved["statement"] == rule["statement"] == choice["statement"]
        assert saved["pause_revision"] == rule["pause_revision"] and not saved["paused"]


def test_program_proposal_budget_reaches_the_approved_plan(workspace, monkeypatch):
    packet = formalization.draft({"vertices": ["a", "b"], "edges": [["a", "b"]], "colors": 2},
                                 "Two-colour graph", domain="graph-coloring")
    formalization.confirm(packet["id"], packet["version"], packet["packet_sha256"], [], "Fixture", REASON)
    with Store() as store:
        offered = {item["id"]: item["claims"] for item in automation.templates(store)["templates"]}
        graph, = offered["observe"]
        assert graph["proof_available"] and graph["metric"] == "exact-closure"
        document = {"claim_id": graph["claim_id"], "packet_id": graph["packet_id"], "template": "proof",
                    "priority": 17, "max_rounds": 2, "proof_timeout_seconds": 20, "proof_max_attempts": 3,
                    "budget_seconds": 124}
        proposal = store.transaction("human", lambda: automation.propose(store, document))
        assert proposal["actions"] == ["prove", "await-review", "snapshot"]
        assert all(proposal[field] == value for field, value in document.items())
        assert store.transaction("human", lambda: automation.propose(store, document)) == proposal
        edited = store.transaction("human", lambda: automation.propose(store, {**document, "budget_seconds": 130}))
        assert edited["fingerprint"] != proposal["fingerprint"]
        approval = {"policy_id": proposal["policy_id"], "fingerprint": proposal["fingerprint"], "reason": REASON}
        with pytest.raises(automation.AutomationError, match="stale"):
            automation.approve(store, {**approval, "policy_id": edited["policy_id"]})
        with monkeypatch.context() as unavailable, Store() as incomplete:
            unavailable.delenv("RM_AGENT_DSN")
            with pytest.raises(automation.AutomationError, match="worker_unavailable"):
                incomplete.transaction("human", lambda: automation.approve(incomplete, approval))
        assert not automation.review(store, proposal["policy_id"])["approved"]
        for _ in range(2):
            assert store.transaction("human", lambda: automation.approve(store, approval))["approved"]
        store.transaction("human", lambda: automation.set_paused(store, {**approval, "paused": True, "revision": 0}))
        resume = {**approval, "paused": False, "revision": 1}
        with monkeypatch.context() as unavailable, Store() as incomplete:
            unavailable.delenv("RM_AGENT_DSN")
            with pytest.raises(automation.AutomationError, match="worker_unavailable"):
                incomplete.transaction("human", lambda: automation.set_paused(incomplete, resume))
        assert automation.review(store, proposal["policy_id"])["paused"]
        assert not store.transaction("human", lambda: automation.set_paused(store, resume))["paused"]
        assert not automation.review(store, edited["policy_id"])["approved"]
        plan, = store.query("scheduler", "SELECT rm.prepare_research_progress_plan(%s) AS id", proposal["policy_id"])
    saved = research_plans.show(plan["id"])
    assert saved["plan"]["budget_seconds"] == 62
    proof, = [step for step in saved["steps"] if step["action"] == "prove"]
    assert (proof["priority"], proof["timeout_seconds"], proof["max_attempts"]) == (17, 20, 3)


def test_a_second_workspace_cannot_read_or_authorize_the_proposal(workspace, monkeypatch, tmp_path):
    with Store() as store:
        original = {"claim_id": frozen_claim(store), "template": "observe"}
        rule = store.transaction("human", lambda: automation.propose(store, original))
    # Exercise the read projections against the schema immediately preceding pause support.
    with disposable_project_logins(revision="0092") as logins, monkeypatch.context() as other:
        for key, value in logins.items():
            other.setenv(key, value)
        project = paths.initialize_workspace(tmp_path / "other")
        with paths.use_workspace(project, strict=True):
            bind_workspace(project)
            with Store() as store:
                assert not workbench_sections.progress(store)["policies"]
                with pytest.raises(automation.AutomationError, match="missing"):
                    automation.propose(store, {**original, "packet_id": rule["packet_id"], "priority": 0})
                with pytest.raises(automation.AutomationError, match="missing"):
                    automation.approve(store, {"policy_id": rule["policy_id"], "fingerprint": rule["fingerprint"],
                                               "reason": REASON})
                local = {"claim_id": frozen_claim(store), "template": "observe"}
                previous = store.transaction("human", lambda: automation.propose(store, local))
                saved, = workbench_sections.progress(store)["policies"]
                assert saved["pause_revision"] is previous["pause_revision"] is None
                assert not saved["paused"] and not previous["paused"]
