# SPDX-License-Identifier: Apache-2.0
"""Only an explicitly marked, bounded, entire reviewed document identifies a scope premise."""

import json
from uuid import uuid4

import pytest

from research_multiplier.workflows import work_result_premise as results, workbench_premises as premise


pytestmark = pytest.mark.offline
DOCUMENT = {"type": "trellin.scope-premise", "version": 1, "wording": "Two equals itself.",
            "lean": "(2 : Nat) = 2", "question": "Is this an intended premise?",
            "impact": "The revised scope would explicitly assume this proposition."}


def test_exact_document_and_no_text_inference():
    body = json.dumps(DOCUMENT)
    fields = {k: v for k, v in DOCUMENT.items() if k not in ("type", "version")}
    assert premise.delivery_statement({"kind": "draft", "body": body}) == fields
    for invalid in ("Two equals itself.", "Example: " + body, body + "\n" + body,
                    '{"type":"ignored",' + body[1:], json.dumps({**DOCUMENT, "version": True}),
                    json.dumps({**DOCUMENT, "claim_id": "target chosen by the model"}),
                    json.dumps({**DOCUMENT, "wording": " "}), json.dumps({**DOCUMENT, "question": "x" * 901})):
        assert premise.delivery_statement({"kind": "draft", "body": invalid}) is None
    for kind in ("review", "patch"):
        assert premise.delivery_statement({"kind": kind, "body": body}) is None


def test_scope_output_is_bounded_and_abstention_cannot_form_a_candidate():
    fields = {k: v for k, v in DOCUMENT.items() if k not in ("type", "version")}
    result = {"summary": "Proposed hypothesis", "premise": fields}
    draft = premise.build_scope_delivery(result)
    assert draft["kind"] == "draft" and draft["summary"] == result["summary"]
    assert json.loads(draft["body"]) == DOCUMENT and premise.delivery_statement(draft) == fields
    abstain = {"summary": "More evidence needed", "premise": None, "reason": json.dumps(DOCUMENT)}
    explanation = premise.build_scope_delivery(abstain)
    assert abstain["reason"] in explanation["body"] and premise.delivery_statement(explanation) is None
    for invalid in ({**result, "premise": None}, {**result, "reason": "Conflicting outputs"},
                    {**result, "premise": {**fields, "claim_id": "invented"}},
                    {**result, "premise": {**fields, "lean": "等" * 6000}},
                    {**abstain, "reason": " "}, {**result, "summary": ["Malformed"]}):
        with pytest.raises(ValueError):
            premise.build_scope_delivery(invalid)


def test_new_mode_requires_the_approved_goal_and_old_deliveries_remain_inspectable(monkeypatch):
    claim, goal = str(uuid4()), uuid4()
    direction = {"claim_id": claim, "proof_note": None}
    scope = {"id": goal, "frame_sha256": "a" * 64, "contract_sha256": "b" * 64, "basis_current": True,
             "claim_status": "open", "recorded_status": "open", "claim_kind": "researcher_claim"}
    scope["target"] = {"statement": "Original goal.", "formal": {"lean": {"proposition": "True"}}, "extra": "private"}
    monkeypatch.setattr(premise, "_scope", lambda store, identifier: scope)
    monkeypatch.setattr(premise, "_duplicate", lambda *args: False)
    context = premise.work_scope(None, direction)
    assert context["goal_statement"] == {"wording": "Original goal.", "lean": "True"}
    target = context["scope_target"]
    assert target == {"claim_id": claim, "goal_id": str(goal), "frame_sha256": "a" * 64, "contract_sha256": "b" * 64}
    pinned = {"claim_id": claim, "node_id": "goal:" + claim, "draft_revision": str(uuid4())}
    assert premise.work_scope(None, {**direction, "proof_note": pinned}) == context
    assert premise.work_scope(None, {**direction, "proof_note": {**pinned, "node_id": "item:other"}}) is None
    assert premise.work_scope(None, {**direction, "proof_note": {**pinned, "claim_id": str(uuid4())}}) is None
    assert premise.work_scope(None, {"claim_id": None}) is None
    scope["claim_status"] = "needs_recheck"
    assert premise.work_scope(None, direction) is None
    scope["claim_status"] = "open"

    basis = {"proposal": {"target": {"claim_id": claim, "contract_sha256": target["contract_sha256"],
                                     "node_id": "goal:" + claim}, "basis": {"proof_note": None}}, "inputs": []}
    origin = {"run_id": str(uuid4()), "delivery": {"task_id": "d", "delivery_sha256": "c" * 64},
              "accepting_review": {"task_id": "r"}}
    outputs = {"d": {"kind": "draft", "body": json.dumps(DOCUMENT)}, "r": {"kind": "review", "decision": "accept"}}
    plan = {"output": premise.SCOPE_PREMISE_OUTPUT, **context}
    expected = results._candidate(None, basis, outputs, origin, {})
    assert expected[0]["target"]["goal_id"] == str(goal)
    assert results._candidate(None, basis, outputs, origin, plan) == expected
    for field in ("lean", "wording"):
        assert results._candidate(None, basis, outputs, origin, {
            **plan, "goal_statement": {**context["goal_statement"], field: "changed"},
        }) == (None, "scope_premise_changed")
    for key in target:
        assert results._candidate(None, basis, outputs, origin, {
            **plan, "scope_target": {**target, key: "another value"},
        }) == (None, "scope_premise_changed")
    assert results._candidate(None, basis, outputs, origin, {"output": premise.SCOPE_PREMISE_OUTPUT}) == (
        None, "scope_premise_changed",
    )
