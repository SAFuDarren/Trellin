"""Create, approve and stop automation rules from the workbench (#94).

An automation rule is a research progress policy. The workbench offers templates backed by the existing rule
engine, lists the claims each template can run on and says what is missing elsewhere, proposes the exact policy
for review, and records approval and stopping with the same database functions as `advance propose`,
`advance approve` and `advance stop`. Proposing never runs anything; only an approved rule is worked on.
"""

from uuid import UUID

from research_multiplier.workflows import research_progress, workbench_proof_tasks
from research_multiplier.workflows.proof_graph import _CLAIM_ORDER, _CLAIMS_FROM, _CLAIMS_VISIBLE

# Deterministic Lean reuse and reductions with zero model rounds, and observation of verified evidence.
TEMPLATES = ("lean-reuse", "observe")
_ACTOR = "Trellin local researcher"


class AutomationError(ValueError):
    def __init__(self, code):
        self.code = code if code.startswith("automation.") else f"automation.{code}"
        super().__init__(self.code)


_CANDIDATES = """
SELECT claim.id AS claim_id, claim.title, claim.domain, claim.sensitivity,
       claim.contract_snapshot ->> 'statement' AS statement, packet.id AS packet_id, packet.packet_sha256,
       coalesce(choice.route = 'deterministic_proof', false) AS proof_available,
       coalesce(packet.proof_ready, false) AS proof_ready, lean.id AS lean_statement_id,
       coalesce(lean.check_ready, false) AS lean_ready
""" + _CLAIMS_FROM + """
    LEFT JOIN LATERAL (
        SELECT p.id, p.proof_ready, p.packet_sha256 FROM rm.formalization_status p
        WHERE p.claim_id = claim.id AND NOT p.superseded ORDER BY p.version DESC LIMIT 1
    ) packet ON true
    LEFT JOIN LATERAL rm.choose_research_route(packet.id) choice ON true
    LEFT JOIN LATERAL (
        SELECT s.id, s.check_ready FROM rm.lean_statement_status s
        WHERE s.packet_id = packet.id AND s."current" AND s.body ->> 'theorem' = 'RMTheory.expected'
    ) lean ON true
""" + _CLAIMS_VISIBLE


def _missing(template, row):
    """The prerequisite a claim lacks for a template, or None when the template can run on it."""
    if row["packet_id"] is None:
        return "basis"
    if not row["proof_ready"]:
        return "questions"
    if template == "lean-reuse" and (row["domain"] != "lean-core" or not row["lean_ready"]):
        return "lean_statement"
    if template == "proof" and not row["proof_available"]:
        return "solver"
    return None


def _metric(row):
    return "flow-interval-width" if row["domain"] == "fixed-directed-max-flow" else "exact-closure"


def templates(store):
    """Each template with the claims it can run on now and the prerequisite missing for the others."""
    rows = store.query("human", _CANDIDATES + _CLAIM_ORDER + " LIMIT 100")
    local_routes = (any(row["sensitivity"] == "restricted" and _missing("lean-reuse", row) is None for row in rows)
                    and workbench_proof_tasks.configured_local_model("restricted") is not None)
    return {"templates": [
        {"id": template, "claims": [
            {"claim_id": str(row["claim_id"]), "title": row["title"], "missing": _missing(template, row),
             "statement": row["statement"], "packet_id": str(row["packet_id"]) if row["packet_id"] else None,
             "packet_sha256": row["packet_sha256"], "proof_available": row["proof_available"],
             "metric": _metric(row),
             **({"lean_statement_id": str(row["lean_statement_id"])}
                if template == "lean-reuse" and row["lean_ready"] else {}),
             **({"local_routes": True} if local_routes and template == "lean-reuse" and row["sensitivity"] == "restricted"
                and _missing(template, row) is None else {})}
            for row in rows
        ]}
        for template in TEMPLATES
    ]}


def _specification(template, row):
    packet = str(row["packet_id"])
    if template == "lean-reuse":
        return {"packet_id": packet, "lean_statement_id": str(row["lean_statement_id"]), "metric": "exact-closure",
                "actions": ["lean"], "lean_model_rounds": 0}
    actions = list(research_progress._ACTIONS) if template == "proof" else []
    return {"packet_id": packet, "metric": _metric(row), "actions": actions}


def _fields(document, fields):
    if not isinstance(document, dict) or document.keys() != fields:
        raise AutomationError("invalid")


def _uuid(value):
    try:
        return UUID(value)
    except (AttributeError, TypeError, ValueError):
        raise AutomationError("invalid") from None


def _reason(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        raise AutomationError("reason")
    return value.strip()


def _bounded(value, lower, upper):
    if type(value) is not int or not lower <= value <= upper:
        raise AutomationError("invalid")
    return value


def _settings(template, document):
    """Accept the original template request or a complete edit of the displayed frozen scope."""
    fields = {"claim_id", "template"}
    if template in TEMPLATES and document.keys() == fields:
        return {}
    fields.update(("packet_id", "priority"))
    if template == "lean-reuse":
        fields.add("lean_statement_id")
    if template == "proof":
        fields.update(("max_rounds", "proof_timeout_seconds", "proof_max_attempts", "budget_seconds"))
    _fields(document, fields)
    settings = {"priority": _bounded(document["priority"], -100, 100)}
    if template == "proof":
        rounds = _bounded(document["max_rounds"], 1, 4)
        timeout = _bounded(document["proof_timeout_seconds"], 1, 240)
        attempts = _bounded(document["proof_max_attempts"], 1, 4)
        budget = _bounded(document["budget_seconds"], rounds * (timeout * attempts + 2), 36000)
        settings.update(max_rounds=rounds, proof_timeout_seconds=timeout, proof_max_attempts=attempts,
                        budget_seconds=budget)
    return settings


def propose(store, document):
    """Recheck the scope and build a proposal without granting any model or execution permissions."""
    if not isinstance(document, dict) or document.get("template") not in (*TEMPLATES, "proof"):
        raise AutomationError("invalid")
    template = document["template"]
    settings = _settings(template, document)
    claim_id = _uuid(document["claim_id"])
    scope = {key: str(_uuid(document[key])) for key in ("packet_id", "lean_statement_id") if key in document}
    rows = store.query("human", _CANDIDATES + " AND claim.id = %s", claim_id)
    if not rows:
        raise AutomationError("missing")
    row = rows[0]
    if any(str(row[key]) != expected for key, expected in scope.items()):
        raise AutomationError("stale")
    missing = _missing(template, row)
    if missing:
        raise AutomationError(f"unavailable_{missing}")
    policy = research_progress.propose({**_specification(template, row), **settings}, store=store)
    return review(store, policy["id"])


_REVIEW = """
SELECT p.id, p.claim_id, c.title AS claim_title, p.policy, p.policy_sha256, p.state, p.approved_at,
       p.packet_id, p.packet_sha256, p.contract_sha256,
       CASE WHEN c.contract_sha256 = p.contract_sha256 THEN c.contract_snapshot ->> 'statement' END AS statement,
       (to_jsonb(p) ->> 'pause_revision')::integer AS pause_revision,
       coalesce((to_jsonb(p) ->> 'paused')::boolean, false) AS paused,
       p.stopped_at, p.proposed_at
FROM rm.research_progress_status p JOIN rm.claims c ON c.id = p.claim_id WHERE p.id = %s
"""


def review(store, policy_id):
    """The exact proposal a researcher approves: claim, actions, model allowance and budget."""
    rows = store.query("human", _REVIEW, policy_id)
    if not rows:
        raise AutomationError("missing")
    row = rows[0]
    policy = row["policy"]
    # Saved Lean rules keep the generic action list empty, just like observation.
    # Only the original proposal represents Lean as a single action.
    lean = policy.get("lean")
    actions = policy.get("actions")
    template = "lean-reuse" if lean is not None or actions == ["lean"] else "proof" if actions else "observe"
    routes = workbench_proof_tasks.signed_local_routes(policy)
    return {
        **routes,
        **({"requires_connection_review": True} if lean and "public_model" in lean else {}),
        "policy_id": str(row["id"]), "claim_id": str(row["claim_id"]), "claim_title": row["claim_title"],
        "statement": row["statement"], "packet_id": str(row["packet_id"]), "packet_sha256": row["packet_sha256"],
        "contract_sha256": row["contract_sha256"],
        "lean_statement_id": lean.get("statement_id") if lean else policy.get("lean_statement_id"),
        "lean_statement_sha256": lean.get("statement_sha256") if lean else policy.get("lean_statement_sha256"),
        "priority": policy.get("priority", 0), "proof_timeout_seconds": policy.get("proof_timeout_seconds"),
        "proof_max_attempts": policy.get("proof_max_attempts"),
        "fingerprint": row["policy_sha256"], "state": row["state"],
        "paused": row["paused"], "pause_revision": row["pause_revision"],
        "approved": row["approved_at"] is not None, "stopped": row["stopped_at"] is not None,
        "template": template,
        "metric": policy.get("metric"), "actions": actions,
        "model_rounds": lean["model_rounds"] if lean is not None else policy.get("lean_model_rounds", 0),
        "budget_seconds": policy.get("budget_seconds"), "max_rounds": policy.get("max_rounds"),
    }


def approve(store, document):
    """Approve exactly the reviewed proposal. A changed proposal has a different fingerprint and is refused."""
    result, _ = approve_once(store, document)
    return result


def approve_once(store, document):
    """Serialize a workbench confirmation with Proof task and decide whether to launch after commit."""
    _fields(document, {"policy_id", "fingerprint", "reason"})
    policy_id, reason = _uuid(document["policy_id"]), _reason(document["reason"])
    claim_id = review(store, policy_id)["claim_id"]
    store.query("human", "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", f"workbench-proof:{claim_id}")
    current = review(store, policy_id)
    if current["fingerprint"] != document["fingerprint"]:
        raise AutomationError("stale")
    if current["stopped"]:
        raise AutomationError("stopped")
    # A connected model needs an explicit destination and transfer confirmation
    # in Proof task. The generic worker cannot start a connected policy.
    if current.get("requires_connection_review"):
        raise AutomationError("connection_review")
    if current["approved"]:
        return current, False
    _require_worker(store, current)
    # Only the first approval may start work. A duplicate click is not a request to run again.
    research_progress.approve(policy_id, current["fingerprint"], _ACTOR, reason, store=store)
    return review(store, policy_id), True


def _require_worker(store, current):
    try:
        # The deterministic proof command needs the agent role even though it makes no model calls.
        needs_agent = current["model_rounds"] or current["template"] == "proof"
        roles = ("scheduler", "verifier", "agent") if needs_agent else ("scheduler", "verifier")
        store.verify_runtime_roles(roles=roles)
    except (ValueError, OSError):
        raise AutomationError("worker_unavailable") from None


def set_paused(store, document):
    """Change scheduling for an existing approval without changing the rule or its budget."""
    _fields(document, {"policy_id", "fingerprint", "revision", "paused", "reason"})
    policy_id, reason = _uuid(document["policy_id"]), _reason(document["reason"])
    revision, paused = document["revision"], document["paused"]
    if type(revision) is not int or not 0 <= revision < 2**31 or type(paused) is not bool:
        raise AutomationError("invalid")
    current = review(store, policy_id)
    if current["stopped"]:
        raise AutomationError("stopped")
    if current["pause_revision"] is None:
        raise AutomationError("upgrade")
    if (not current["approved"] or current["fingerprint"] != document["fingerprint"]
            or current["pause_revision"] != revision or current["paused"] == paused):
        raise AutomationError("stale")
    if not paused:
        _require_worker(store, current)
    store.query("human", "SELECT rm.set_research_progress_paused(%s,%s,%s,%s,%s)",
                policy_id, current["fingerprint"], revision, paused, reason)
    return review(store, policy_id)


def stop(store, document):
    """Stop a rule. Its plans stop; recorded results and run history stay."""
    _fields(document, {"policy_id", "reason"})
    policy_id, reason = _uuid(document["policy_id"]), _reason(document["reason"])
    review(store, policy_id)
    research_progress.stop(policy_id, reason, store=store)
    return review(store, policy_id)
