"""Project recorded deliveries and evidence using their exact workspace references."""

import base64
import binascii
from datetime import datetime, timezone
import json
import re
import secrets
from uuid import UUID

from . import (
    computation_workflow,
    proof_graph,
    work_result_relation,
    workbench_agent_work,
    workbench_research_issues,
    workbench_squad_runs,
)
from .workbench_agent_work import AgentWorkError, read_task_rows


DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
_MAX_CURSOR_CHARS = 512
_BASE64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_ISO_FRACTION_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}[Tt ]\d{2}:\d{2}:\d{2})(?:\.(\d{1,6}))?([Zz]|[+-]\d{2}:?\d{2})?$"
)


class ResultsError(ValueError):
    """Invalid bounded results query or cursor."""


def _workspace_scope(store):
    workspace_id = getattr(store, "workspace_id", None)
    if workspace_id is not None:
        return str(workspace_id)
    return str(getattr(store, "database", None) or "")


def _parse_iso_datetime(value, *, require_tz=False):
    if not isinstance(value, str) or not value or ("T" not in value and "t" not in value and " " not in value):
        raise ValueError("Invalid ISO-8601 datetime.")
    text = value[:-1] + "+00:00" if value.endswith(("Z", "z")) else value
    match = _ISO_FRACTION_RE.fullmatch(text)
    if match:
        stem, fraction, offset = match.groups()
        if fraction is not None:
            text = f"{stem}.{fraction.ljust(6, '0')}{offset or ''}"
    parsed = datetime.fromisoformat(text)
    if require_tz and (parsed.tzinfo is None or parsed.utcoffset() is None):
        raise ValueError("Timezone offset required.")
    return parsed


def _sort_timestamp(value):
    parsed = _parse_iso_datetime(value)
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def _encode_cursor(kind, scope, timestamp, record_id):
    if timestamp is None:
        timestamp_iso = None
    elif hasattr(timestamp, "isoformat"):
        timestamp_iso = timestamp.isoformat()
    else:
        timestamp_iso = str(timestamp)
    payload = {"v": 1, "k": kind, "w": scope, "t": timestamp_iso, "id": str(record_id)}
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor, expected_kind, expected_scope):
    if not isinstance(cursor, str) or not 0 < len(cursor) <= _MAX_CURSOR_CHARS or not _BASE64URL_RE.fullmatch(cursor):
        raise ResultsError("results.invalid_cursor")
    padding = "=" * (-len(cursor) % 4)
    if len(padding) == 3:
        raise ResultsError("results.invalid_cursor")
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii") + padding.encode("ascii"))
        payload = json.loads(raw.decode("utf-8"))
        if not isinstance(payload, dict) or payload.keys() != {"v", "k", "w", "t", "id"}:
            raise ValueError
        if type(payload["v"]) is not int or payload["v"] != 1:
            raise ValueError
        if not isinstance(payload["k"], str) or payload["k"] != expected_kind:
            raise ValueError
        scope = payload["w"]
        if not isinstance(scope, str) or not secrets.compare_digest(
            scope.encode("utf-8"), expected_scope.encode("utf-8")
        ):
            raise ValueError
        id_text = payload["id"]
        if not isinstance(id_text, str):
            raise ValueError
        record_id = UUID(id_text)
        timestamp_text = payload["t"]
        if expected_kind in ("evidence", "delivery_attachment"):
            if not isinstance(timestamp_text, str) or not timestamp_text:
                raise ValueError
            timestamp = _parse_iso_datetime(timestamp_text, require_tz=True)
        else:
            if timestamp_text is None:
                timestamp = None
            elif isinstance(timestamp_text, str) and timestamp_text:
                timestamp = _parse_iso_datetime(timestamp_text, require_tz=False)
            else:
                raise ValueError
    except (ValueError, TypeError, UnicodeDecodeError, binascii.Error) as error:
        raise ResultsError("results.invalid_cursor") from error
    return timestamp, record_id


def parse_page_limit(raw):
    if raw is None:
        return DEFAULT_PAGE_SIZE
    if isinstance(raw, bool):
        raise ResultsError("results.invalid_limit")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str) and raw and raw.isascii() and raw.isdigit():
        value = int(raw)
    else:
        raise ResultsError("results.invalid_limit")
    if not 1 <= value <= MAX_PAGE_SIZE:
        raise ResultsError("results.invalid_limit")
    return value


def _review_receipt(task):
    review = task.get("review")
    attempt = task["attempt"]
    if (review and review.get("generation") == attempt.get("generation") == task["generation"]
            and review.get("delivery_sha256") == attempt["result_sha256"]):
        return {key: review[key] for key in ("id", "delivery_sha256", "decision", "reviewed_at")}
    return None


def _predecessor_id(spec):
    identifier = spec.get("predecessor_id")
    if not isinstance(identifier, str):
        return None
    # Match PostgreSQL's UUID input syntax used by the historical result page.
    if identifier.startswith("{") and identifier.endswith("}"):
        identifier = identifier[1:-1]
    if not re.fullmatch(r"[0-9a-fA-F]{4}(?:-?[0-9a-fA-F]{4}){7}", identifier):
        return None
    return str(UUID(identifier))


def _result(task, deliveries, *, stage=None):
    spec = task["spec"]
    attempt = task["attempt"]
    status, reason = "unplaced", "claim_binding_unavailable"
    predecessor = None
    if spec["mode"] == "review" or stage == "rework":
        previous = deliveries.get(_predecessor_id(spec))
        if (previous and previous["workspace_id"] == task["workspace_id"] and previous["user_id"] == task["user_id"]
                and previous["generation"] == previous["attempt"]["generation"]
                and previous["attempt"]["result_sha256"] == spec.get("predecessor_sha256")):
            if spec["mode"] == "review":
                status, reason = "supporting", "review_of_delivery"
            predecessor = {
                "task_id": previous["id"], "generation": previous["generation"],
                "delivery_sha256": previous["attempt"]["result_sha256"],
            }
        elif spec["mode"] == "review":
            reason = "predecessor_unavailable"
    archived = task.get("archived_workspace_id")
    if archived:
        status, reason = "historical", "archived_delivery"
    return {
        **({"archived_workspace_id": archived} if archived else {}),
        "task_id": task["id"], "generation": task["generation"], "title": spec["title"], "mode": spec["mode"],
        "agent_id": spec["agent_id"], "agent_name": spec.get("agent_name") or spec["name"],
        "delivery_sha256": attempt["result_sha256"], "delivered_at": attempt["finished_at"], "status": task["state"],
        "review": _review_receipt(task), "placement": {"status": status, "reason": reason}, "predecessor": predecessor,
    }


def _after_results_cursor(item, cursor_ts, cursor_id):
    item_id = UUID(item["task_id"])
    delivered_at = item["delivered_at"]
    if cursor_ts is None:
        return delivered_at is None and item_id > cursor_id
    if delivered_at is None:
        return True
    item_ts = _sort_timestamp(delivered_at)
    target_ts = cursor_ts.astimezone(timezone.utc) if cursor_ts.tzinfo is not None else cursor_ts.replace(tzinfo=timezone.utc)
    return item_ts < target_ts or (item_ts == target_ts and item_id > cursor_id)


def _results_page(items, counts, limit, scope, *, available=True, kind="results"):
    has_more = len(items) > limit
    page_items = items[:limit]
    next_cursor = (
        _encode_cursor(kind, scope, page_items[-1]["delivered_at"], page_items[-1]["task_id"])
        if has_more else None
    )
    return {
        "available": available, "items": page_items, "counts": counts,
        "page": {"limit": limit, "has_more": has_more, "next_cursor": next_cursor},
    }


def _stored_results_page(store, limit, scope, cursor_ts, cursor_id, *, linked, kind="results"):
    query = (
        "SELECT rm.read_work_result_linked_page(%s, %s, %s) AS result" if linked
        else "SELECT rm.read_work_result_page(%s, %s, %s) AS result"
    )
    page = workbench_agent_work._query(store, "human", query, cursor_ts, cursor_id, limit)
    items = []
    for row in page["rows"]:
        task, previous = row["task"], row["predecessor"]
        squad = row["squad"]
        item = _result(task, {previous["id"]: previous} if previous else {}, stage=squad["stage"] if squad else None)
        item["placement"] = row["placement"]
        if decision := row.get("placement_decision"):
            item["placement_decision"] = decision
        if squad:
            item["squad"] = squad
        items.append(item)
    return _results_page(items, page["counts"], limit, scope, kind=kind)


def list_results(store, limit=DEFAULT_PAGE_SIZE, cursor=None):
    limit = parse_page_limit(limit)
    scope = _workspace_scope(store)
    cursor_ts, cursor_id = _decode_cursor(cursor, "results", scope) if cursor is not None else (None, None)
    if cursor_ts is not None and cursor_ts.tzinfo is None:
        cursor_ts = cursor_ts.replace(tzinfo=timezone.utc)
    installed, = store.query("human", """
        SELECT to_regprocedure('rm.read_work_result_page(timestamptz,uuid,integer)') IS NOT NULL AS installed,
               to_regprocedure('rm.read_work_result_linked_page(timestamptz,uuid,integer)') IS NOT NULL AS linked
    """)
    if installed["installed"]:
        return _stored_results_page(store, limit, scope, cursor_ts, cursor_id, linked=installed["linked"])

    tasks = read_task_rows(store)
    if tasks is None:
        return _results_page([], {"unplaced": 0, "supporting": 0}, limit, scope, available=False)
    deliveries = {task["id"]: task for task in tasks if (task["attempt"] or {}).get("result_sha256")}
    counts = {"unplaced": 0, "supporting": 0}
    items = []
    for task in deliveries.values():
        item = _result(task, deliveries)
        status = item["placement"]["status"]
        counts[status] = counts.get(status, 0) + 1
        items.append(item)
    non_null = [item for item in items if item["delivered_at"] is not None]
    null_items = [item for item in items if item["delivered_at"] is None]
    non_null.sort(key=lambda item: UUID(item["task_id"]))
    non_null.sort(key=lambda item: _sort_timestamp(item["delivered_at"]), reverse=True)
    null_items.sort(key=lambda item: UUID(item["task_id"]))
    ordered = non_null + null_items
    filtered = [item for item in ordered if _after_results_cursor(item, cursor_ts, cursor_id)] if cursor is not None else ordered
    return _results_page(filtered, counts, limit, scope)


def _recorded_task_placement(store, task_id):
    installed, = store.query("human", """
        SELECT to_regprocedure('rm.read_work_result_task_placement(uuid)') IS NOT NULL AS installed
    """)
    if not installed["installed"]:
        return {}
    return workbench_agent_work._query(
        store, "human", "SELECT rm.read_work_result_task_placement(%s) AS result", task_id,
    ) or {}


_CANVAS_DECISIONS = """
    WITH signed AS MATERIALIZED (
        SELECT id, rm.read_work_result_placement(id, false)->'decision' AS decision
        FROM unnest(%s::uuid[]) selected(id)
    )
    SELECT signed.id::text AS run_id, signed.decision->>'recorded_at' AS recorded_at,
           signed.decision #> '{basis,accepting_review}' AS accepting_review,
           signed.decision #> '{basis,proposal,basis,proof_note}' AS proof_note,
           signed.decision #> '{basis,inputs}' AS inputs,
           CASE WHEN claim.status IN ('archived', 'superseded') THEN claim.status::text
                ELSE effective.status::text END AS target_claim_status
    FROM signed
    LEFT JOIN rm.claims claim ON claim.id = (signed.decision->>'claim_id')::uuid
        AND claim.contract_sha256 = signed.decision #>> '{basis,proposal,target,contract_sha256}'
    LEFT JOIN rm.claim_foundation_status effective ON effective.id = claim.id
"""


def canvas_work_results(store, limit, cursor, current_observations):
    """Page the recorded Work dispositions with their exact contextual map references."""
    kind, scope = "canvas_work_results", _workspace_scope(store)
    limit = parse_page_limit(limit)
    after_time, after_id = _decode_cursor(cursor, kind, scope) if cursor is not None else (None, None)
    installed, = store.query("human", """
        SELECT to_regprocedure('rm.read_work_result_linked_page(timestamptz,uuid,integer)') IS NOT NULL AS linked
    """)
    if not installed["linked"]:
        return _results_page([], {}, limit, scope, available=False, kind=kind)
    if after_time is not None and after_time.tzinfo is None:
        after_time = after_time.replace(tzinfo=timezone.utc)
    page = _stored_results_page(store, limit, scope, after_time, after_id, linked=True, kind=kind)
    run_ids = [UUID(item["placement_decision"]["run_id"]) for item in page["items"] if "placement_decision" in item]
    metadata = {row["run_id"]: row for row in store.query("human", _CANVAS_DECISIONS, run_ids)} if run_ids else {}
    files = None
    for item in page["items"]:
        # A researcher can sign a contextual attachment without adopting the research claim.
        item.update(formal_verification="not_recorded", adoption="not_recorded", source_fidelity="not_recorded")
        if not (decision := item.get("placement_decision")):
            continue
        detail = metadata[decision["run_id"]]
        decision.update(detail)
        pins = detail["inputs"]
        if not pins:
            item["source_fidelity"] = "not_pinned"
        elif item.get("archived_workspace_id"):
            item["source_fidelity"] = "historical"
        else:
            if files is None:
                files = workbench_research_issues._observed_files(store.workspace_id, current_observations())
            item["source_fidelity"] = workbench_research_issues._inputs_status(pins, store.workspace_id, files)
    return page


def result_detail(store, task_id):
    """Open one delivered Agent work result using only authorized workspace records."""
    if not workbench_agent_work.installed(store):
        return {"available": False, "item": None}
    selected = workbench_agent_work._get(store, str(task_id))
    if selected is None or not workbench_agent_work._has_delivery(selected):
        return None

    origins_checked = workbench_agent_work._add_squad_origins(store, [selected])
    origin = selected.get("squad_run")
    # The bounded origin lookup is installed after read_squad_run. A hidden run returns NULL.
    run = workbench_agent_work._query(store, "human", "SELECT rm.read_squad_run(%s) AS result",
                                      UUID(origin["run_id"])) if origin else None
    step = next((entry for entry in run["steps"] if entry["task_id"] == selected["id"]
                 and _matches_squad_receipt(selected, run, entry)), None) if run else None

    deliveries = {}
    stage = step["stage"] if step else None
    spec = selected["spec"]
    if (spec["mode"] == "review" or stage == "rework") and (parent := _predecessor_id(spec)):
        previous = workbench_agent_work._get(store, parent)
        if previous is not None and workbench_agent_work._has_delivery(previous):
            deliveries[previous["id"]] = previous
    item = _result(selected, deliveries, stage=stage)
    if step and run is not None:
        item["squad"] = {"run_id": run["id"], "offer_id": run["offer_id"], "stage": stage,
                         "verdict": step["verdict"], "outcome": run["outcome"]}
        _squad_history_placement(item, run, step)
    item.update(_recorded_task_placement(store, task_id))
    try:
        workbench_agent_work._delivery(selected)
    except AgentWorkError as error:
        if error.code != "agentWork.deliveryUnavailable":
            raise
        original_available = False
    else:
        original_available = True
    detail = {"available": True, "item": item, "original_available": original_available}
    # A missing run projection is normal for old databases and unavailable run context.
    if (origins_checked and not origin and original_available and item["status"] == "delivered"
            and not item["review"] and not item.get("archived_workspace_id")):
        detail["awaiting_human_review"] = True
    return detail


def _squad_history_placement(item, run, step):
    stage = step["stage"]
    if run.get("archived_workspace_id"):
        item["placement"] = {"status": "historical", "reason": "archived_run"}
    elif stage in ("execute", "review") and any(
        entry["stage"] == "rework" and entry["result_sha256"] for entry in run["steps"]
    ):
        item["placement"] = {"status": "historical", "reason": "superseded_by_rework"}
    elif stage in ("execute", "rework") and any(
        entry["stage"] == ("review" if stage == "execute" else "review-rework") and entry["verdict"] == "return"
        and (entry["predecessor_id"], entry["predecessor_sha256"]) == (step["task_id"], step["result_sha256"])
        for entry in run["steps"]
    ):
        item["placement"] = {"status": "unplaced", "reason": "squad_review_returned"}


def _squad_receipt(step):
    return {"task_id": step["task_id"], "generation": step["generation"], "delivery_sha256": step["result_sha256"]}


def _matches_squad_receipt(task, run, step):
    attempt = task.get("attempt") or {}
    spec = task["spec"]
    mode = "review" if step["stage"] in ("review", "review-rework") else "draft"
    return (
        task["workspace_id"] == run["workspace_id"] and task["user_id"] == run["user_id"]
        and task["generation"] == attempt.get("generation") == step["generation"]
        and attempt.get("result_sha256") == step["result_sha256"] and spec["mode"] == mode
        and (spec.get("predecessor_id"), spec.get("predecessor_sha256"))
        == (step["predecessor_id"], step["predecessor_sha256"])
    )


def squad_results(store, run_id, *, recorded_placement=True, approved_plan=None):
    """Reconcile an exact visible Squad run, including restored and superseded receipts."""
    try:
        run = workbench_squad_runs.read_run(store, run_id)["run"]
    except AgentWorkError as error:
        if error.code == "agentWork.upgrade":
            return {"available": False, "run": None, "items": [], "final_delivery": None, "accepting_review": None}
        raise

    if approved_plan is not None:
        approved_plan.update(run["plan"])
    steps = [step for step in run["steps"] if step["result_sha256"]]
    recorded = {step["task_id"]: step for step in steps}
    rows = store.query(
        "human", "SELECT rm.read_agent_work(requested.id) AS result FROM unnest(%s::uuid[]) AS requested(id)",
        [UUID(identifier) for identifier in recorded],
    ) if recorded else []
    tasks = {}
    for row in rows:
        task = row["result"]
        if task and task["id"] in recorded and _matches_squad_receipt(task, run, recorded[task["id"]]):
            tasks[task["id"]] = task

    items = []
    archived = run.get("archived_workspace_id")
    for step in steps:
        identifier = step["task_id"]
        if identifier in tasks:
            item = _result(tasks[identifier], tasks, stage=step["stage"])
            _squad_history_placement(item, run, step)
        else:
            item = {**_squad_receipt(step), "status": "unavailable", "review": None, "predecessor": None,
                    "placement": {"status": "unplaced", "reason": "delivery_record_unavailable"}}
        items.append({**item, "squad_stage": step["stage"], "squad_verdict": step["verdict"]})

    final_delivery = accepting_review = None
    if accepted := workbench_squad_runs.accepted_delivery_steps(run):
        final_delivery, accepting_review = map(_squad_receipt, accepted)
        if recorded_placement and final_delivery["task_id"] in tasks:
            placement = _recorded_task_placement(store, UUID(final_delivery["task_id"]))
            for item in items:
                if item["task_id"] == final_delivery["task_id"]:
                    item.update(placement)
                    break
    summary = {key: run[key] for key in ("id", "offer_id", "state", "stage", "outcome")}
    if archived:
        summary["archived_workspace_id"] = archived
    return {"available": True, "run": summary, "items": items,
            "final_delivery": final_delivery, "accepting_review": accepting_review}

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


_EVIDENCE_PAGE = """
WITH totals AS (
    SELECT
        count(*) FILTER (WHERE claim.id IS NULL)::integer AS _total_unplaced,
        count(*) FILTER (WHERE claim.id IS NOT NULL
                         AND claim.status IN ('superseded', 'archived'))::integer AS _total_historical,
        count(*) FILTER (WHERE claim.id IS NOT NULL
                         AND claim.status NOT IN ('superseded', 'archived'))::integer AS _total_attached
    FROM rm.evidence e
    LEFT JOIN rm.claims claim ON (claim.id, claim.contract_sha256) = (e.claim_id, e.contract_sha256)
                            AND claim.kind = 'researcher_claim' AND claim.frozen_at IS NOT NULL
),
page_ids AS (
    SELECT id, issued_at
    FROM rm.evidence
    WHERE (%s::timestamptz IS NULL
           OR issued_at < %s::timestamptz
           OR (issued_at = %s::timestamptz AND id > %s::uuid))
    ORDER BY issued_at DESC, id ASC
    LIMIT %s
),
page_rows AS (
    SELECT e.id AS evidence_id, e.claim_id, e.contract_sha256, e.issuance_sha256, e.issued_at,
           e.kind, e.verdict, e.diff_status, e.review_status, e.needs_recheck,
           e.artifact_sha256, e.attempt_id, e.audit_attempt_id, e.verification_attempt_id,
           e.verifier_name, e.verifier_version, e.lean_check_id,
           claim.status AS recorded_claim_status, claim.id AS matched_claim_id,
           review.id AS review_id, review.actor_ref AS reviewed_by, review.decided_at AS reviewed_at,
           CASE WHEN checked."current" AND checked.packet_id = (
               SELECT graph_packet.id FROM (""" + proof_graph._CURRENT_PACKET + """) graph_packet
           ) THEN checked.id END AS graph_check_id
    FROM page_ids page_entry
    -- Keep the expensive review and staleness view keyed by the selected IDs.
    JOIN LATERAL (
        SELECT * FROM rm.evidence_foundation_status scoped
        WHERE scoped.id = page_entry.id
        OFFSET 0
    ) e ON true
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
)
SELECT totals._total_attached, totals._total_historical, totals._total_unplaced, page_rows.*
FROM totals
LEFT JOIN page_rows ON true
ORDER BY page_rows.issued_at DESC, page_rows.evidence_id ASC
"""


def _evidence_placement(row):
    if row["matched_claim_id"] is None:
        return {"status": "unplaced", "reason": "frozen_claim_unavailable", "node_id": None}
    if row["recorded_claim_status"] in ("superseded", "archived"):
        return {"status": "historical", "reason": row["recorded_claim_status"], "node_id": None}
    if row["graph_check_id"]:
        return {"status": "attached", "reason": "recorded_check", "node_id": f"lean:{row['graph_check_id']}"}
    return {"status": "attached", "reason": "frozen_claim", "node_id": f"goal:{row['claim_id']}"}


_EXCLUDED_EVIDENCE_KEYS = (
    "_total_attached", "_total_historical", "_total_unplaced", "matched_claim_id", "graph_check_id",
)


def _evidence_record(row):
    item = {key: value for key, value in row.items() if key not in _EXCLUDED_EVIDENCE_KEYS}
    item["placement"] = _evidence_placement(row)
    return item


def _evidence_installed(store):
    return store.query("human", """
        SELECT to_regclass('rm.evidence_foundation_status') IS NOT NULL AS installed
    """)[0]["installed"]


def _selected_evidence(store, evidence_id):
    rows = store.query("human", _EVIDENCE + " WHERE e.id = %s", evidence_id)
    return _evidence_record(rows[0]) if rows else None


def list_evidence(store, limit=DEFAULT_PAGE_SIZE, cursor=None):
    """Read one bounded page of recorded evidence versions and full-scope totals."""
    limit = parse_page_limit(limit)
    installed = _evidence_installed(store)
    scope = _workspace_scope(store)
    cursor_ts, cursor_id = _decode_cursor(cursor, "evidence", scope) if cursor is not None else (None, None)
    if not installed:
        return {
            "available": False,
            "items": [],
            "counts": {"attached": 0, "historical": 0, "unplaced": 0},
            "page": {"limit": limit, "has_more": False, "next_cursor": None},
        }
    rows = store.query("human", _EVIDENCE_PAGE, cursor_ts, cursor_ts, cursor_ts, cursor_id, limit + 1)
    if rows:
        counts = {
            "attached": rows[0].get("_total_attached") or 0,
            "historical": rows[0].get("_total_historical") or 0,
            "unplaced": rows[0].get("_total_unplaced") or 0,
        }
    else:
        counts = {"attached": 0, "historical": 0, "unplaced": 0}
    fetched = [_evidence_record(row) for row in rows if row.get("evidence_id") is not None]
    has_more = len(fetched) > limit
    page_items = fetched[:limit]
    next_cursor = (
        _encode_cursor("evidence", scope, page_items[-1]["issued_at"], page_items[-1]["evidence_id"])
        if has_more
        else None
    )
    return {
        "available": True,
        "items": page_items,
        "counts": counts,
        "page": {"limit": limit, "has_more": has_more, "next_cursor": next_cursor},
    }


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
    detail = {"available": True, "receipt": receipt, "frozen_scope": scope, "check": checked,
              "source_fidelity": {"status": "not_recorded"}, "literature": literature}
    computation = computation_workflow.evidence_computation(store, evidence_id)
    if computation is not None:
        if computation["needs_recheck"]:
            receipt = {**receipt, "needs_recheck": True}
            detail["receipt"] = receipt
        detail["computation"] = computation
    return detail


def _placement_pin_problem(input_status, proof_note_status):
    if input_status != "ready":
        if input_status == "needs_recheck":
            return "needs_recheck", "input_changed"
        return "unresolved", "source_unavailable"
    if proof_note_status == "needs_recheck":
        return "needs_recheck", "proof_note_changed"
    if proof_note_status == "unavailable":
        return "unresolved", "proof_note_unavailable"
    return None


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
    if problem := _placement_pin_problem(offer["input_status"], offer["proof_note_status"]):
        return problem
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
            if status == "candidate" and receipt is not None else None}


def _delivery_map_target(store, offer):
    direction = offer["direction"]
    claim_id, note = direction["claim_id"], direction["proof_note"]
    if claim_id is None:
        return "unresolved", "offer_claim_unbound", None
    rows = store.query("human", """
        SELECT claim.contract_sha256, claim.status::text AS recorded_status, effective.status
        FROM rm.claims claim JOIN rm.claim_foundation_status effective ON effective.id = claim.id
        WHERE claim.id = %s AND claim.kind = 'researcher_claim' AND claim.contract_sha256 IS NOT NULL
    """, UUID(claim_id))
    if not rows:
        return "unresolved", "claim_unavailable", None
    claim, = rows
    if claim["recorded_status"] in {"archived", "superseded"}:
        return "historical", "claim_" + claim["recorded_status"], None
    if claim["status"] == "needs_recheck":
        return "needs_recheck", "claim_needs_recheck", None
    note_status = workbench_research_issues.proof_note_status(store, note)
    if problem := _placement_pin_problem(offer["input_status"], note_status):
        return (*problem, None)
    node_id = f"goal:{claim_id}"
    if note is not None:
        if note["claim_id"] != claim_id:
            return "unresolved", "claim_mismatch", None
        graph = proof_graph.snapshot(store, UUID(claim_id), references=False)
        node = next((node for node in graph["nodes"] if node["id"] == note["node_id"]), None)
        if node is None:
            return "unresolved", "node_unavailable", None
        if node["status"] in {"needs_recheck", "withdrawn", "waiting_for_reduction"}:
            return "needs_recheck", "node_needs_recheck", None
        node_id = node["id"]
    return "candidate", "recorded_proof_note" if note else "recorded_claim", {
        "claim_id": claim_id, "contract_sha256": claim["contract_sha256"], "node_id": node_id,
    }


def _reviewed_delivery_basis(store, projection, current_observations, *, outputs=None):
    run = projection["run"]
    delivery, review = projection["final_delivery"], projection["accepting_review"]
    if delivery is None or review is None:
        return "unresolved", "reviewed_delivery_unavailable", None
    items = {item["task_id"]: item for item in projection["items"] if item["status"] != "unavailable"}
    for receipt in (delivery, review):
        item = items.get(receipt["task_id"])
        if item is None:
            return "unresolved", "delivery_record_unavailable", None
        if item["review"] and item["review"]["decision"] == "return":
            return "unresolved", "human_review_returned", None
    try:
        for receipt in (delivery, review):
            task = workbench_agent_work._get(store, receipt["task_id"])
            attempt = (task or {}).get("attempt") or {}
            if (not task or attempt.get("result_sha256") != receipt["delivery_sha256"]
                    or attempt.get("generation") != receipt["generation"]):
                return "unresolved", "delivery_record_unavailable", None
            if task.get("review") and task["review"]["decision"] == "return":
                return "unresolved", "human_review_returned", None
            output = workbench_agent_work._delivery(task)
            if outputs is not None:
                outputs[receipt["task_id"]] = output
    except AgentWorkError as error:
        if error.code != "agentWork.deliveryUnavailable":
            raise
        return "unresolved", "delivery_artifact_unavailable", None
    try:
        offer = workbench_research_issues.read_offer_status(store, UUID(run["offer_id"]), current_observations)
    except workbench_research_issues.ResearchIssuePreviewError as error:
        if str(error) != "research_issue.not_found":
            raise
        return "unresolved", "offer_unavailable", None
    status, reason, target = _delivery_map_target(store, offer)
    note = offer["direction"]["proof_note"]
    if target is None:
        return status, reason, None
    proposal = {
        "kind": "contextual_attachment", "target": target, "delivery": delivery,
        "basis": {"offer_id": run["offer_id"], "run_id": run["id"], "proof_note": note},
    }
    return status, reason, {"proposal": proposal, "accepting_review": review, "inputs": offer["inputs"]}


def _delivery_placement_preview(store, run_id, current_observations, *, outputs=None, approved_plan=None):
    """Find the recorded graph context of an exact independently reviewed delivery."""
    projection = squad_results(store, run_id, recorded_placement=False, approved_plan=approved_plan)
    run = projection["run"]
    basis = None
    if not projection["available"]:
        status, reason = "unresolved", "storage_unavailable"
    elif run.get("archived_workspace_id"):
        status, reason = "historical", "archived_run"
    else:
        status, reason, basis = _reviewed_delivery_basis(store, projection, current_observations, outputs=outputs)
    return {
        "available": projection["available"], "run": run, "delivery": projection["final_delivery"],
        "accepting_review": projection["accepting_review"], "placement": {"status": status, "reason": reason},
        "proposal": basis["proposal"] if basis else None, "formal_verification": "not_recorded",
        "adoption": "not_recorded",
    }, basis


def _placement_installed(store):
    return store.query("human", """
        SELECT to_regprocedure('rm.read_work_result_placement(uuid,boolean)') IS NOT NULL AS installed
    """)[0]["installed"]


def _read_placement(store, run_id, *, candidate=False):
    return workbench_agent_work._query(
        store, "human", "SELECT rm.read_work_result_placement(%s,%s) AS result", run_id, candidate,
    )


def delivery_placement(store, run_id, current_observations):
    """Return the live placement status together with any immutable prior decision."""
    outputs = {}
    preview, basis = _delivery_placement_preview(store, run_id, current_observations, outputs=outputs)
    if not preview["available"] or not _placement_installed(store):
        return preview
    record = _read_placement(store, run_id, candidate=basis is not None)
    if record is None:
        raise AgentWorkError("missing")
    decision = record["decision"]
    if decision is not None and basis == decision["basis"]:
        preview["placement"]["status"] = "attached" if decision["decision"] == "attach" else "dismissed"
        preview["proposal"] = None
    token = (
        record["proposal_sha256"] if decision is None and basis is not None and basis == record["candidate"] else None
    )
    if basis is not None and basis == (decision["basis"] if decision is not None else record["candidate"]):
        relation = work_result_relation.preview(store, basis, outputs)
        if relation is not None:
            preview["relation_preview"] = relation
    if token is not None and basis is not None:
        preview["candidate_inputs"] = basis["inputs"]
    return {**preview, "decision": decision, "proposal_sha256": token}


def decide_delivery_placement(store, document, current_observations, verify_sources):
    """Sign or dismiss the exact offer, delivery, review and graph target previewed by the researcher."""
    fields = {"run_id", "action_id", "decision", "proposal_sha256"}
    if not isinstance(document, dict) or document.keys() != fields:
        raise AgentWorkError("invalid")
    run_id = UUID(workbench_agent_work._uuid(document["run_id"]))
    action_id = UUID(workbench_agent_work._uuid(document["action_id"]))
    decision, digest = document["decision"], document["proposal_sha256"]
    if decision not in ("attach", "dismiss") or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise AgentWorkError("invalid")
    if not _placement_installed(store):
        raise AgentWorkError("upgrade")

    record = _read_placement(store, run_id, candidate=True)
    if record is None:
        raise AgentWorkError("missing")
    if "archived_workspace_id" in record:
        raise AgentWorkError("stale")
    prior = record["decision"]
    if prior is not None:
        if (prior["action_id"], prior["decision"], prior["proposal_sha256"]) == (str(action_id), decision, digest):
            return {"decision": prior}
        raise AgentWorkError("stale")
    if digest != record["proposal_sha256"]:
        raise AgentWorkError("stale")

    _, basis = _delivery_placement_preview(store, run_id, current_observations)
    if basis is None or basis != record["candidate"]:
        raise AgentWorkError("stale")
    if basis["inputs"]:
        workbench_research_issues.verify_inputs(store.workspace_id, basis["inputs"], verify_sources)
    recorded = workbench_agent_work._query(
        store, "human", "SELECT rm.record_work_result_placement(%s,%s,%s,%s::rm.sha256_hex) AS result",
        run_id, action_id, decision, digest,
    )
    return {"decision": recorded}


def list_delivery_attachments(store, claim_id, limit=None, cursor=None):
    """Page recorded contextual attachments. The exact-run view reports their live fidelity."""
    limit = parse_page_limit(limit)
    kind, scope = "delivery_attachment", f"{_workspace_scope(store)}:{claim_id}"
    after_time, after_id = _decode_cursor(cursor, kind, scope) if cursor is not None else (None, None)
    installed = _placement_installed(store)
    rows = store.query("human", "SELECT * FROM rm.list_work_result_attachments(%s,%s,%s,%s)",
                       claim_id, after_time, after_id, limit + 1) if installed else []
    items = [row["result"] for row in rows[:limit]]
    has_more = len(rows) > limit
    next_cursor = _encode_cursor(kind, scope, items[-1]["recorded_at"], items[-1]["run_id"]) if has_more else None
    return {
        "available": installed, "items": items,
        "page": {"limit": limit, "has_more": has_more, "next_cursor": next_cursor},
    }
