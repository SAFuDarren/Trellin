# SPDX-License-Identifier: Apache-2.0
"""Review an explicitly structured scope premise in an independently accepted Squad delivery."""

import json
import re
from uuid import UUID

from research_multiplier.protocol.serialization import fingerprint

from . import workbench_agent_work as work, workbench_premises as premises, workbench_research_issues as issues
from . import workbench_results as results


_TYPE = "trellin.scope-premise"
_LIMITS = {"wording": 4000, "lean": 16000, "question": 900, "impact": 2000}


def _distinct_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate proposal field")
    return fields


def _statement(delivery):
    if not isinstance(delivery, dict) or delivery.get("kind") != "draft":
        return None
    body = delivery.get("body")
    if not isinstance(body, str) or len(body) > 16000:
        return None
    try:
        doc = json.loads(body, object_pairs_hook=_distinct_fields)
        if (not isinstance(doc, dict) or doc.keys() != {"type", "version", *_LIMITS}
                or doc["type"] != _TYPE or type(doc["version"]) is not int or doc["version"] != 1):
            return None
        return {key: premises._text(doc[key], limit) for key, limit in _LIMITS.items()}
    except (RecursionError, ValueError):
        return None


def _prior(store, origin, claim_id):
    """The authorized run supplies the complete receipt pair before any condition is readable here."""
    rows = store.query("human", """
        SELECT q.id, q.request_sha256, q.body -> 'work_result' AS proposal, q.action, q.reason,
               q.version_id, revised.claim_id AS revised_claim_id
        FROM rm.research_goal_status original
        JOIN rm.research_condition_status q ON q.goal_id = original.id
        LEFT JOIN rm.research_goal_status revised ON revised.id = q.revised_goal_id
        WHERE original.claim_id = %s AND q.body ->> 'origin' = 'workbench_premise'
          -- An ordinary condition can also be requested by a scheduler. Its JSON alone
          -- cannot identify a Workbench decision. Goal creation is a human-only operation.
          AND (q.requested_by = original.proposed_by OR q.requested_by = revised.proposed_by
               OR EXISTS (SELECT FROM pg_roles actor WHERE actor.rolname = q.requested_by
                          AND pg_has_role(actor.oid, 'rm_human', 'USAGE')
                          AND NOT pg_has_role(actor.oid, 'rm_scheduler', 'MEMBER')
                          AND NOT pg_has_role(actor.oid, 'rm_agent', 'MEMBER')
                          AND NOT pg_has_role(actor.oid, 'rm_verifier', 'MEMBER')))
          AND q.body ->> 'kind' = 'interpretation'
          AND q.body #>> '{work_result,target,goal_id}' = original.id::text
          AND q.body #>> '{work_result,target,claim_id}' = original.claim_id::text
          AND q.body #>> '{work_result,target,frame_sha256}' = original.frame_sha256
          AND q.body ->> 'statement' = q.body #>> '{work_result,statement,wording}'
          AND q.body #>> '{formal,lean,proposition}' = q.body #>> '{work_result,statement,lean}'
          AND (q.action = 'reject' OR revised.revision_of = original.id)
          AND q.action IN ('revise','reject') AND q.body #> '{work_result,basis}' @> %s::jsonb
    """, UUID(claim_id), store.json(origin))
    if not rows:
        return None
    if len(rows) != 1:
        raise work.AgentWorkError("stale")
    row, = rows
    proposal = row["proposal"]
    record = {"condition_id": str(row["id"]), "condition_sha256": row["request_sha256"],
              "decision": row["action"], "reason": row["reason"], "basis": proposal,
              "proposal_sha256": fingerprint(proposal)}
    if row["action"] == "revise":
        if not row["revised_claim_id"] or not row["version_id"]:
            raise work.AgentWorkError("stale")
        claim, version = str(row["revised_claim_id"]), str(row["version_id"])
        record.update(revised_claim_id=claim, version_id=version,
                      relation={"kind": "scope", "source": "item:" + version, "target": "goal:" + claim})
    return record


def _candidate(store, basis, outputs, origin):
    context = basis["proposal"]
    target = context["target"]
    if target["node_id"] != "goal:" + target["claim_id"]:
        return None, "offer_not_bound_to_goal"
    review = outputs.get(origin["accepting_review"]["task_id"])
    if not isinstance(review, dict) or review.get("kind") != "review" or review.get("decision") != "accept":
        return None, "reviewed_delivery_unavailable"
    statement = _statement(outputs.get(origin["delivery"]["task_id"]))
    if statement is None:
        return None, "structured_scope_premise_required"
    scope = premises._scope(store, UUID(target["claim_id"]))
    if scope is None:
        return None, "scope_premise_unavailable"
    if not scope["basis_current"] or scope["claim_status"] in premises._INACTIVE:
        return None, "claim_needs_recheck"
    if premises._duplicate(store, scope, statement["wording"], statement["lean"]):
        return None, "scope_premise_duplicate"
    # These are the two proposed endpoints. The decision later returns actual item and claim IDs.
    edge = {"kind": "proposed_scope_premise", "prerequisite": "proposed_hypothesis", "dependent": "revised_goal",
            "source": "proposed-hypothesis:" + origin["delivery"]["delivery_sha256"],
            "target": "proposed-revision:" + fingerprint({"run_id": origin["run_id"], "goal_id": str(scope["id"]),
                                                          "frame_sha256": scope["frame_sha256"]})}
    proposal = {"kind": "scope_premise", "version": 1, "statement": statement,
                "target": {**target, "goal_id": str(scope["id"]), "frame_sha256": scope["frame_sha256"]},
                "basis": {**origin, "inputs": basis["inputs"], "proof_note": context["basis"]["proof_note"]},
                "relation": edge}
    return proposal, "reviewed_scope_premise"


def preview(store, run_id, current_observations):
    outputs = {}
    state, basis = results._delivery_placement_preview(store, run_id, current_observations, outputs=outputs)
    response = {**state, "proposal": None, "proposal_sha256": None, "decision": None}
    run, delivery, review = state["run"], state["delivery"], state["accepting_review"]
    if not run or not delivery or not review:
        return response
    origin = {"workspace_id": run.get("archived_workspace_id") or str(store.workspace_id),
              "user_id": str(store.local_user()["id"]), "run_id": run["id"], "offer_id": run["offer_id"],
              "delivery": delivery, "accepting_review": review}
    if basis is not None:
        claim_id = basis["proposal"]["target"]["claim_id"]
    else:
        # Offers are immutable. Resolve the indexed original goal even when its input or note is stale.
        offers = issues._read_offers(store, UUID(run["offer_id"]))
        claim_id = offers[0]["direction"].get("claim_id") if offers else None
    prior = _prior(store, origin, claim_id) if claim_id else None
    response["decision"] = prior
    if basis is None:
        return response
    proposal, reason = _candidate(store, basis, outputs, origin)
    if proposal is None:
        response["placement"] = {"status": "needs_recheck" if reason == "claim_needs_recheck" else "unresolved",
                                 "reason": reason}
    elif prior is None:
        response.update(placement={"status": "candidate", "reason": reason}, proposal=proposal,
                        proposal_sha256=fingerprint(proposal))
    elif proposal == prior["basis"]:
        response["placement"] = {"status": "revised" if prior["decision"] == "revise" else "dismissed",
                                 "reason": "recorded_scope_premise_decision"}
    else:
        response["placement"] = {"status": "needs_recheck", "reason": "scope_premise_changed"}
    return response


def decide(store, document, current_observations, verify_sources):
    if not isinstance(document, dict) or document.keys() != {"run_id", "proposal_sha256", "decision", "reason"}:
        raise work.AgentWorkError("invalid")
    run_id = UUID(work._uuid(document["run_id"]))
    digest, action = document["proposal_sha256"], document["decision"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or action not in ("revise", "reject"):
        raise work.AgentWorkError("invalid")
    reason = premises._text(document["reason"], 2000)
    # Reusing the same candidate after an interrupted response must recover the single original decision.
    store.query("human", "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", f"work-result-premise:{run_id}")
    current = preview(store, run_id, current_observations)
    if not current["available"]:
        raise work.AgentWorkError("upgrade")
    if current["run"].get("archived_workspace_id"):
        raise work.AgentWorkError("stale")
    prior = current["decision"]
    if prior is not None:
        if (prior["proposal_sha256"], prior["decision"], prior["reason"]) == (digest, action, reason):
            return {"decision": prior}
        raise work.AgentWorkError("stale")
    if current["proposal_sha256"] != digest:
        raise work.AgentWorkError("stale")
    proposal = current["proposal"]
    target, basis = proposal["target"], proposal["basis"]
    anchor = {key: target[key] for key in ("claim_id", "frame_sha256")}
    scope, _ = premises._review(store, anchor, set())
    if str(scope["id"]) != target["goal_id"]:
        raise work.AgentWorkError("stale")
    if basis["inputs"]:
        issues.verify_inputs(store.workspace_id, basis["inputs"], verify_sources)
    condition = premises._propose(store, scope, proposal["statement"], work_result=proposal)
    premises.decide(store, {**anchor, "id": condition["id"], "sha256": condition["sha256"],
                            "decision": action, "reason": reason}, work_result=proposal)
    record = _prior(store, basis, target["claim_id"])
    if not record or record["proposal_sha256"] != digest:
        raise work.AgentWorkError("stale")
    return {"decision": record}
