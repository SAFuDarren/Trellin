# SPDX-License-Identifier: Apache-2.0
"""Only an explicitly marked, bounded, entire reviewed document identifies a scope premise."""

import json

import pytest

from research_multiplier.workflows import work_result_premise as premise


pytestmark = pytest.mark.offline
DOCUMENT = {"type": "trellin.scope-premise", "version": 1, "wording": "Two equals itself.",
            "lean": "(2 : Nat) = 2", "question": "Is this an intended premise?",
            "impact": "The revised scope would explicitly assume this proposition."}


def test_exact_document_and_no_text_inference():
    body = json.dumps(DOCUMENT)
    fields = {k: v for k, v in DOCUMENT.items() if k not in ("type", "version")}
    assert premise._statement({"kind": "draft", "body": body}) == fields
    for invalid in ("Two equals itself.", "Example: " + body, body + "\n" + body,
                    '{"type":"ignored",' + body[1:], json.dumps({**DOCUMENT, "version": True}),
                    json.dumps({**DOCUMENT, "claim_id": "target chosen by the model"}),
                    json.dumps({**DOCUMENT, "wording": " "}), json.dumps({**DOCUMENT, "question": "x" * 901})):
        assert premise._statement({"kind": "draft", "body": invalid}) is None
    for kind in ("review", "patch"):
        assert premise._statement({"kind": kind, "body": body}) is None
