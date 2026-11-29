"""Project recorded deliveries and evidence using their exact workspace references."""

from . import proof_graph
from .workbench_agent_work import read_task_rows


def _review_receipt(task):
    review = task.get("review")
    attempt = task["attempt"]
    if (review and review.get("generation") == attempt.get("generation") == task["generation"]
            and review.get("delivery_sha256") == attempt["result_sha256"]):
        return {key: review[key] for key in ("id", "delivery_sha256", "decision", "reviewed_at")}
    return None


def _result(task, deliveries):
    spec = task["spec"]
    attempt = task["attempt"]
    status, reason = "unplaced", "claim_binding_unavailable"
    predecessor = None
    if spec["mode"] == "review":
        previous = deliveries.get(spec.get("predecessor_id"))
        if previous and previous["attempt"]["result_sha256"] == spec.get("predecessor_sha256"):
            status, reason = "supporting", "review_of_delivery"
            predecessor = {
                "task_id": previous["id"], "generation": previous["generation"],
                "delivery_sha256": previous["attempt"]["result_sha256"],
            }
        else:
            reason = "predecessor_unavailable"
    return {
        "task_id": task["id"], "generation": task["generation"], "title": spec["title"], "mode": spec["mode"],
        "agent_id": spec["agent_id"], "agent_name": spec.get("agent_name") or spec["name"],
        "delivery_sha256": attempt["result_sha256"], "delivered_at": attempt["finished_at"], "status": task["state"],
        "review": _review_receipt(task), "placement": {"status": status, "reason": reason}, "predecessor": predecessor,
    }


def list_results(store):
    tasks = read_task_rows(store)
    deliveries = {task["id"]: task for task in tasks or [] if (task["attempt"] or {}).get("result_sha256")}
    counts = {"unplaced": 0, "supporting": 0}
    items = []
    for task in deliveries.values():
        item = _result(task, deliveries)
        counts[item["placement"]["status"]] += 1
        items.append(item)
    return {"available": tasks is not None, "items": items, "counts": counts}


_EVIDENCE = """
SELECT e.id AS evidence_id, e.claim_id, e.contract_sha256, e.issuance_sha256, e.issued_at,
       e.kind, e.verdict, e.diff_status, e.review_status, e.needs_recheck,
       e.artifact_sha256, e.attempt_id, e.audit_attempt_id, e.verification_attempt_id,
       e.verifier_name, e.verifier_version, e.lean_check_id,
       claim.status AS recorded_claim_status, claim.id AS matched_claim_id,
       review.id AS review_id, review.actor_ref AS reviewed_by, review.decided_at AS reviewed_at,
       CASE WHEN checked."current" AND checked.packet_id = (
           SELECT graph_packet.id FROM (""" + proof_graph._CURRENT_PACKET + """) graph_packet
       ) THEN checked.id END AS graph_check_id
FROM rm.evidence_foundation_status e
LEFT JOIN rm.claims claim ON (claim.id, claim.contract_sha256) = (e.claim_id, e.contract_sha256)
                        AND claim.kind = 'researcher_claim' AND claim.frozen_at IS NOT NULL
LEFT JOIN rm.lean_check_status checked ON checked.id = e.lean_check_id AND checked.evidence_id = e.id
                                      AND (checked.claim_id, checked.contract_sha256) = (claim.id, claim.contract_sha256)
LEFT JOIN LATERAL (
    SELECT d.id, d.actor_ref, d.decided_at FROM rm.decisions d
    WHERE (d.evidence_id, d.claim_id, d.contract_sha256) = (e.id, e.claim_id, e.contract_sha256)
      AND d.action IN ('approve', 'return')
    ORDER BY d.sequence_no DESC LIMIT 1
) review ON true
ORDER BY e.issued_at DESC, e.id
"""


def _evidence_placement(row):
    if row["matched_claim_id"] is None:
        return {"status": "unplaced", "reason": "frozen_claim_unavailable", "node_id": None}
    if row["recorded_claim_status"] in ("superseded", "archived"):
        return {"status": "historical", "reason": row["recorded_claim_status"], "node_id": None}
    if row["graph_check_id"]:
        return {"status": "attached", "reason": "recorded_check", "node_id": f"lean:{row['graph_check_id']}"}
    return {"status": "attached", "reason": "frozen_claim", "node_id": f"goal:{row['claim_id']}"}


def list_evidence(store):
    """Read every recorded evidence version, independently of the Agent task or map window."""
    counts = {"attached": 0, "historical": 0, "unplaced": 0}
    installed = store.query("human", """
        SELECT to_regclass('rm.evidence_foundation_status') IS NOT NULL AS installed
    """)[0]["installed"]
    items = []
    if installed:
        for row in store.query("human", _EVIDENCE):
            placement = _evidence_placement(row)
            counts[placement["status"]] += 1
            items.append({key: value for key, value in row.items() if key not in ("matched_claim_id", "graph_check_id")}
                         | {"placement": placement})
    return {"available": installed, "items": items, "counts": counts}
