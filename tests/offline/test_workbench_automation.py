# SPDX-License-Identifier: Apache-2.0
"""Automation templates name what a claim lacks and validate requests before touching the database (#94)."""

import pytest

from research_multiplier.workflows import workbench_automation as automation

pytestmark = pytest.mark.offline
CLAIM = "11111111-1111-4111-8111-111111111111"
PACKET = "22222222-2222-4222-8222-222222222222"
STATEMENT = "33333333-3333-4333-8333-333333333333"
MANUAL = {"claim_id": CLAIM, "template": "observe", "packet_id": PACKET, "priority": 0}
LEAN = {**MANUAL, "template": "lean-reuse", "lean_statement_id": STATEMENT}
PROOF = {**MANUAL, "template": "proof", "max_rounds": 2, "proof_timeout_seconds": 20,
         "proof_max_attempts": 3, "budget_seconds": 124}


def row(**values):
    return {"packet_id": "p", "proof_ready": True, "domain": "lean-core", "lean_ready": True, **values}


@pytest.mark.parametrize("values, lean, observe", [
    ({}, None, None),
    ({"packet_id": None}, "basis", "basis"),
    ({"proof_ready": False}, "questions", "questions"),
    ({"lean_ready": False}, "lean_statement", None),
    ({"domain": "fixed-directed-max-flow", "lean_ready": False}, "lean_statement", None),
])
def test_each_template_reports_the_missing_prerequisite(values, lean, observe):
    assert automation._missing("lean-reuse", row(**values)) == lean
    assert automation._missing("observe", row(**values)) == observe


def test_templates_build_the_existing_policy_specifications():
    lean = automation._specification("lean-reuse", row(packet_id="p1", lean_statement_id="s1"))
    assert lean == {"packet_id": "p1", "lean_statement_id": "s1", "metric": "exact-closure", "actions": ["lean"],
                    "lean_model_rounds": 0}
    assert automation._specification("observe", row(packet_id="p1"))["actions"] == []
    flow = automation._specification("observe", row(packet_id="p1", domain="fixed-directed-max-flow"))
    assert flow["metric"] == "flow-interval-width"


class NoStore:
    def query(self, *_):
        pytest.fail("Invalid requests are refused before the database is read.")


@pytest.mark.parametrize("document", [
    {**MANUAL, "priority": True}, {**MANUAL, "priority": -101}, {**MANUAL, "priority": 101},
    {**MANUAL, "packet_id": None}, {**MANUAL, "metric": "exact-closure"}, {**MANUAL, "budget_seconds": 1},
    {**MANUAL, "template": "lean-reuse"}, {**LEAN, "lean_model_rounds": 1}, {**LEAN, "lean_model_scope": "local"},
    {**LEAN, "public_model": {}}, {**LEAN, "lean_statement_id": 42}, {**LEAN, "actions": []},
    {"claim_id": CLAIM, "template": "proof"}, {**MANUAL, "template": "proof"},
    {**PROOF, "max_rounds": 5}, {**PROOF, "max_rounds": 0}, {**PROOF, "proof_timeout_seconds": 241},
    {**PROOF, "proof_timeout_seconds": 0}, {**PROOF, "proof_max_attempts": 5}, {**PROOF, "proof_max_attempts": 0},
    {**PROOF, "proof_max_attempts": "2"}, {**PROOF, "max_rounds": 1.0}, {**PROOF, "budget_seconds": 36001},
    {**PROOF, "budget_seconds": 123}, {**PROOF, "budget_seconds": False}, {**PROOF, "lean_statement_id": STATEMENT},
])
def test_manual_rules_reject_forged_actions_and_out_of_bounds_budgets(document):
    with pytest.raises(automation.AutomationError, match="automation.invalid"):
        automation.propose(NoStore(), document)


@pytest.mark.parametrize("document, expected", [
    ({**LEAN, "priority": -100}, {"metric": "exact-closure", "actions": ["lean"], "lean_statement_id": STATEMENT,
                                  "lean_model_rounds": 0, "priority": -100}),
    ({**MANUAL, "priority": 100}, {"metric": "flow-interval-width", "actions": [], "priority": 100}),
    (PROOF, {"metric": "flow-interval-width", "actions": ["prove", "await-review", "snapshot"], "priority": 0,
             "max_rounds": 2, "proof_timeout_seconds": 20, "proof_max_attempts": 3, "budget_seconds": 124}),
])
def test_manual_rules_derive_the_action_and_metric_from_the_selected_claim(monkeypatch, document, expected):
    class Candidate:
        def query(self, *_):
            lean = document["template"] == "lean-reuse"
            return [row(packet_id=PACKET, lean_statement_id=STATEMENT, proof_available=not lean,
                        domain="lean-core" if lean else "fixed-directed-max-flow")]

    def save(specification, *, store):
        assert specification == {"packet_id": PACKET, **expected}
        return {"id": "saved"}

    monkeypatch.setattr(automation.research_progress, "propose", save)
    monkeypatch.setattr(automation, "review", lambda store, identifier: identifier)
    assert automation.propose(Candidate(), document) == "saved"


class SavedRule:
    def __init__(self, policy):
        self.policy = policy

    def query(self, role, sql, identifier):
        return [{"id": identifier, "claim_id": CLAIM, "claim_title": "Sample", "policy": self.policy,
                 "packet_id": PACKET, "packet_sha256": "b" * 64, "contract_sha256": "c" * 64, "statement": "True",
                 "paused": False, "pause_revision": None,
                 "state": "awaiting_approval", "policy_sha256": "a" * 64, "approved_at": None, "stopped_at": None}]

    def verify_runtime_roles(self, roles):
        if "agent" in roles:
            raise ValueError("Missing fixture agent")


@pytest.mark.parametrize("policy, expected, rounds", [
    ({"actions": [], "lean": {"model_rounds": 0}}, "lean-reuse", 0),
    ({"actions": [], "lean": {"model_rounds": 3}, "lean_model_rounds": 1}, "lean-reuse", 3),
    ({"actions": [], "lean": {"private_model": {"provider": "fixture"}, "model_rounds": 2}}, "lean-reuse", 2),
    ({"actions": ["lean"], "lean_model_rounds": 1}, "lean-reuse", 1),
    ({"actions": []}, "observe", 0),
    ({"actions": ["prove", "await-review", "snapshot"]}, "proof", 0),
])
def test_review_reads_the_saved_policy_without_changing_approval_inputs(policy, expected, rounds):
    result = automation.review(SavedRule(policy), "rule")
    assert (result["template"], result["model_rounds"]) == (expected, rounds)
    assert result["actions"] == policy["actions"]
    assert result["fingerprint"] == "a" * 64
    assert result["packet_id"] == PACKET and result["packet_sha256"] == "b" * 64
    assert result["contract_sha256"] == "c" * 64 and result["statement"] == "True"
    assert not result["paused"] and result["pause_revision"] is None
    assert "route_parallelism" not in result


@pytest.mark.parametrize("settings, error", [
    ({}, "worker_unavailable"),
    ({"private_model": {"provider": "fixture"}}, "worker_unavailable"),
    ({"route_parallelism": 2, "route_stall_limit": 1}, "worker_unavailable"),
    ({"public_model": {"provider": "fixture"}}, "connection_review"),
])
def test_model_approval_checks_worker_access_and_preserves_connected_confirmation(monkeypatch, settings, error):
    store = SavedRule({"actions": [], "lean": {"model_rounds": 2, **settings}})
    monkeypatch.setattr(automation.research_progress, "approve", lambda *a, **kw: pytest.fail("Unexpected approval"))
    with pytest.raises(automation.AutomationError, match=error):
        automation.approve(store, {"policy_id": CLAIM, "fingerprint": "a" * 64, "reason": "Synthetic review."})


@pytest.mark.parametrize("action, document, code", [
    (automation.propose, {"claim_id": CLAIM}, "automation.invalid"),
    (automation.propose, {"claim_id": "not-a-uuid", "template": "observe"}, "automation.invalid"),
    (automation.propose, {"claim_id": CLAIM, "template": "run-everything"}, "automation.invalid"),
    (automation.approve, {"policy_id": CLAIM, "fingerprint": "f", "reason": "  "}, "automation.reason"),
    (automation.stop, {"policy_id": CLAIM, "reason": "x", "extra": 1}, "automation.invalid"),
])
def test_requests_are_validated_first(action, document, code):
    with pytest.raises(automation.AutomationError) as error:
        action(NoStore(), document)
    assert error.value.code == code
