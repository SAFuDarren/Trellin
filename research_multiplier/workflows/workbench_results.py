"""Project recorded deliveries and evidence using their exact workspace references."""

from . import proof_graph, workbench_research_issues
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
"""


def _evidence_placement(row):
    if row["matched_claim_id"] is None:
        return {"status": "unplaced", "reason": "frozen_claim_unavailable", "node_id": None}
    if row["recorded_claim_status"] in ("superseded", "archived"):
        return {"status": "historical", "reason": row["recorded_claim_status"], "node_id": None}
    if row["graph_check_id"]:
        return {"status": "attached", "reason": "recorded_check", "node_id": f"lean:{row['graph_check_id']}"}
    return {"status": "attached", "reason": "frozen_claim", "node_id": f"goal:{row['claim_id']}"}


def _evidence_record(row):
    item = {key: value for key, value in row.items() if key not in ("matched_claim_id", "graph_check_id")}
    item["placement"] = _evidence_placement(row)
    return item


def _evidence_installed(store):
    return store.query("human", """
        SELECT to_regclass('rm.evidence_foundation_status') IS NOT NULL AS installed
    """)[0]["installed"]


def _selected_evidence(store, evidence_id):
    rows = store.query("human", _EVIDENCE + " WHERE e.id = %s", evidence_id)
    return _evidence_record(rows[0]) if rows else None


def list_evidence(store):
    """Read every recorded evidence version, independently of the Agent task or map window."""
    counts = {"attached": 0, "historical": 0, "unplaced": 0}
    installed = _evidence_installed(store)
    items = []
    if installed:
        for row in store.query("human", _EVIDENCE + " ORDER BY e.issued_at DESC, e.id"):
            item = _evidence_record(row)
            counts[item["placement"]["status"]] += 1
            items.append(item)
    return {"available": installed, "items": items, "counts": counts}


_FROZEN_SCOPE = """
SELECT c.title, c.contract_snapshot ->> 'statement' AS statement, c.contract_snapshot -> 'hypotheses' AS hypotheses,
       c.contract_snapshot -> 'conclusion' AS conclusion, foundation.status AS effective_status,
       CASE WHEN s.id IS NOT NULL THEN jsonb_build_object(
           'id', checked.id, 'sha256', checked.check_sha256, 'recorded_at', checked.recorded_at,
           'statement_id', s.id, 'statement_sha256', s.statement_sha256, 'statement_version', s.version,
           'target', checked.body ->> 'target', 'statement_type', checked.body ->> 'statement_type',
           'actual_type', checked.body ->> 'actual_type'
       ) END AS checked
FROM rm.claims c JOIN rm.claim_foundation_status foundation ON foundation.id = c.id
LEFT JOIN rm.lean_check_status checked ON checked.id = %s AND checked.evidence_id = %s
    AND (checked.claim_id, checked.contract_sha256) = (c.id, c.contract_sha256)
LEFT JOIN rm.lean_statement_status s ON (s.id, s.statement_sha256) = (checked.statement_id, checked.statement_sha256)
WHERE (c.id, c.contract_sha256) = (%s, %s) AND c.frozen_at IS NOT NULL
"""


def _result_literature(store, claim_id, evidence_id):
    # Before reviewed searches were introduced, a distinct assessment had no required search provenance.
    available = store.query("human", """
        SELECT to_regclass('rm.novelty_review_searches') IS NOT NULL AS installed
    """)[0]["installed"]
    if not available:
        return {"available": False, "claim_sources": [], "reviews": []}
    sources = store.query("human", """
        SELECT id, source_sha256, body #>> '{archive,sha256}' AS archive_sha256,
               body ->> 'identifier' AS identifier, body ->> 'title' AS title,
               body ->> 'locator' AS locator, body ->> 'excerpt' AS excerpt,
               recorded_at, confirmed_by, confirmed_at, retired
        FROM rm.literature_source_status WHERE claim_id = %s ORDER BY recorded_at, id
    """, claim_id)
    reviews = store.query("human", """
        SELECT review.id, review.evidence_id, review.assessment, review.recorded_at, review.actor_ref,
               CASE WHEN review.evidence_id IS NULL THEN 'claim' ELSE 'evidence' END AS scope,
               CASE WHEN latest.review_id = review.id THEN latest.status ELSE 'superseded' END AS status,
               review.report ->> 'search_scope' AS search_scope, review.report ->> 'comparison' AS comparison,
               review.source_ids,
               ARRAY(SELECT link.search_id FROM rm.novelty_review_searches link
                     WHERE link.review_id = review.id ORDER BY link.search_id) AS search_ids
        FROM rm.novelty_reviews review JOIN rm.novelty_review_status latest ON latest.claim_id = review.claim_id
        WHERE review.claim_id = %s AND (review.evidence_id IS NULL OR review.evidence_id = %s)
        ORDER BY review.sequence_no DESC
    """, claim_id, evidence_id)
    return {"available": True, "claim_sources": sources, "reviews": reviews}


def evidence_detail(store, evidence_id):
    """Open one recorded receipt and its frozen scope using only authorized database records."""
    if not _evidence_installed(store):
        return {"available": False, "receipt": None}
    receipt = _selected_evidence(store, evidence_id)
    if receipt is None:
        return None
    scopes = store.query("human", _FROZEN_SCOPE, receipt["lean_check_id"], evidence_id,
                         receipt["claim_id"], receipt["contract_sha256"])
    scope = scopes[0] if scopes else None
    checked = scope.pop("checked") if scope else None
    literature = _result_literature(store, receipt["claim_id"], evidence_id) if scope else None
    return {"available": True, "receipt": receipt, "frozen_scope": scope, "check": checked,
            "source_fidelity": {"status": "not_recorded"}, "literature": literature}


def _contextual_placement(offer, receipt):
    if receipt is None:
        return "unresolved", "evidence_unavailable"
    recorded = receipt["placement"]
    if offer["claim_id"] is None:
        return "unresolved", "offer_claim_unbound"
    if offer["claim_id"] != str(receipt["claim_id"]):
        return "unresolved", "claim_mismatch"
    if recorded["status"] == "historical":
        return "historical", recorded["reason"]
    if recorded["status"] == "unplaced":
        return "unresolved", recorded["reason"]
    if receipt["needs_recheck"]:
        return "needs_recheck", "evidence_needs_recheck"
    if offer["input_status"] != "ready":
        if offer["input_status"] == "needs_recheck":
            return "needs_recheck", "input_changed"
        return "unresolved", "source_unavailable"
    if offer["proof_note_status"] == "needs_recheck":
        return "needs_recheck", "proof_note_changed"
    if offer["proof_note_status"] == "unavailable":
        return "unresolved", "proof_note_unavailable"
    if offer["proof_note"] and offer["proof_note"]["node_id"] != recorded["node_id"]:
        return "unresolved", "node_mismatch"
    return "candidate", "shared_frozen_claim"


def placement_preview(store, offer_id, evidence_id, current_observations):
    """Compare explicit record identities without attributing a delivery or adopting evidence."""
    selected = workbench_research_issues.read_offer_status(store, offer_id, current_observations)
    direction = selected["direction"]
    note = direction["proof_note"]
    offer = {"id": selected["id"], "claim_id": direction["claim_id"], "proof_note": note,
             "proof_note_status": workbench_research_issues.proof_note_status(store, note),
             "inputs": selected["inputs"], "input_status": selected["input_status"]}
    receipt = _selected_evidence(store, evidence_id) if _evidence_installed(store) else None
    status, reason = _contextual_placement(offer, receipt)
    return {"offer": offer, "evidence_id": evidence_id, "receipt": receipt,
            "placement": {"status": status, "reason": reason},
            "proposal": {"kind": "contextual_attachment", "offer_id": offer_id,
                         "claim_id": receipt["claim_id"], "contract_sha256": receipt["contract_sha256"],
                         "node_id": receipt["placement"]["node_id"], "evidence_id": evidence_id}
            if status == "candidate" else None}
