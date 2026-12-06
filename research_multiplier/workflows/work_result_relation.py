# SPDX-License-Identifier: Apache-2.0
"""Project a proposed claim dependency from an independently accepted written delivery."""

import json
import re
from uuid import UUID

from . import proof_graph
from .workbench_premises import _distinct_fields


def _envelope(draft):
    if not isinstance(draft, dict) or draft.get("kind") != "draft":
        return None
    body = draft.get("body")
    if not isinstance(body, str) or len(body) > 16000:
        return None
    try:
        doc = json.loads(body, object_pairs_hook=_distinct_fields)
        if (not isinstance(doc, dict) or doc.keys() != {"type", "version", "prerequisite", "reason"}
                or doc["type"] != "trellin.claim-dependency" or type(doc["version"]) is not int or doc["version"] != 1):
            return None
        endpoint = doc["prerequisite"]
        if not isinstance(endpoint, dict) or endpoint.keys() != {"claim_id", "contract_sha256"}:
            return None
        claim, digest, reason = endpoint["claim_id"], endpoint["contract_sha256"], doc["reason"]
        if (not isinstance(claim, str) or str(UUID(claim)) != claim or not isinstance(digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", digest) or not isinstance(reason, str)
                or not reason.strip() or len(reason) > 2000):
            return None
        reason.encode("utf-8")
    except (RecursionError, ValueError):
        return None
    return endpoint, reason.strip()


def preview(store, basis, outputs):
    context = basis["proposal"]
    delivery, review = context["delivery"], basis["accepting_review"]
    reviewed = outputs.get(review["task_id"])
    if not isinstance(reviewed, dict) or reviewed.get("kind") != "review" or reviewed.get("decision") != "accept":
        return None
    envelope = _envelope(outputs.get(delivery["task_id"]))
    if envelope is None:
        return None
    prerequisite, reason = envelope
    target = context["target"]
    dependent, required = target["claim_id"], prerequisite["claim_id"]
    if target["node_id"] != "goal:" + dependent or required == dependent:
        return None

    # The Workbench human connection is already bound to this exact run and workspace.
    # Use the same recorded proof dependencies as the canvas, without its local layout or a recent-claim limit.
    rows = store.query("human", """
        WITH endpoints AS (
            SELECT claim.id FROM (VALUES (%s::uuid, %s), (%s::uuid, %s)) AS pin(id, digest)
            JOIN rm.claims claim ON (claim.id, claim.contract_sha256) = (pin.id, pin.digest)
            JOIN rm.claim_foundation_status effective ON effective.id = claim.id
            WHERE claim.kind = 'researcher_claim' AND claim.frozen_at IS NOT NULL
              AND claim.status IN ('open', 'proved') AND effective.status IN ('open', 'proved')
              AND NOT EXISTS (SELECT FROM rm.research_goal_status goal
                              WHERE goal.claim_id = claim.id AND NOT goal.basis_current)
        )
        SELECT (SELECT count(*) FROM endpoints) = 2
            AND NOT EXISTS (SELECT FROM rm.claim_edges
                            WHERE (source_id, target_id, kind) = (%s::uuid, %s::uuid, 'depends_on'))
            AND NOT EXISTS (SELECT FROM (""" + proof_graph._CANVAS_CLAIMS + """) graph
                            WHERE graph.id = %s AND graph.uses ? %s) AS eligible
    """, dependent, target["contract_sha256"], required, prerequisite["contract_sha256"],
         dependent, required, dependent, required)
    if not rows[0]["eligible"]:
        return None
    return {
        "kind": "depends_on", "status": "proposed", "version": 1, "reason": reason,
        "dependent": target, "prerequisite": {**prerequisite, "node_id": "goal:" + required},
        "basis": {**context["basis"], "workspace_id": str(store.workspace_id), "delivery": delivery,
                  "accepting_review": review, "inputs": basis["inputs"]},
    }
