# SPDX-License-Identifier: Apache-2.0
"""Verify the Work results projection against the authorized Agent work records."""

from datetime import datetime, timezone
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_multiplier.workflows import workbench_results
from tests.offline.test_workbench_server import agent_work_polling, request, server  # noqa: F401


pytestmark = pytest.mark.offline
_WORKSPACE = str(uuid4())
_USER = str(uuid4())
_DIGEST = "a" * 64
_FINISHED = "2026-01-01T12:00:00+00:00"
_REVIEWED = "2026-01-02T12:00:00+00:00"


def _task(*, mode="draft", digest=_DIGEST, generation=1, **scope):
    return {
        "id": str(uuid4()), "workspace_id": _WORKSPACE, "user_id": _USER,
        "generation": generation, "state": "delivered" if digest else "queued",
        "updated_at": _FINISHED, "created_at": _FINISHED, "review": None,
        "spec": {"mode": mode, "title": "Shared title", "agent_id": str(uuid4()),
                 "agent_name": "Fixture agent", "instructions": "Private instructions", **scope},
        "attempt": {"generation": generation, "result_sha256": digest, "finished_at": _FINISHED if digest else None},
    }


def _store(tasks, *, installed=True):
    def query(role, statement):
        assert role == "human" and "rm.list_agent_work()" in statement
        if "to_regprocedure" in statement:
            return [{"installed": installed}]
        assert installed
        return [{"result": tasks}]

    return SimpleNamespace(query=query)


def test_shared_receipts_keep_distinct_work_and_only_exact_visible_predecessors():
    draft = _task(generation=2)
    other = _task()
    other["spec"]["name"] = other["spec"].pop("agent_name")
    review = _task(mode="review", predecessor_id=draft["id"], predecessor_sha256=_DIGEST)
    stale = _task(mode="review", predecessor_id=draft["id"], predecessor_sha256="b" * 64)
    hidden = _task(mode="review", predecessor_id=str(uuid4()), predecessor_sha256=_DIGEST)

    snapshot = workbench_results.list_results(_store([review, stale, hidden, _task(digest=None), other, draft]))
    items = {item["task_id"]: item for item in snapshot["items"]}
    assert len(snapshot["items"]) == len(items) == 5
    assert snapshot["available"] and snapshot["counts"] == {"unplaced": 4, "supporting": 1}
    assert items[draft["id"]]["generation"] == 2
    assert items[other["id"]]["agent_id"] == other["spec"]["agent_id"]
    assert items[other["id"]]["agent_name"] == "Fixture agent"
    assert items[review["id"]]["placement"] == {"status": "supporting", "reason": "review_of_delivery"}
    assert items[review["id"]]["predecessor"] == {"task_id": draft["id"], "generation": 2, "delivery_sha256": _DIGEST}
    for task in (draft, other, stale, hidden):
        expected = "predecessor_unavailable" if task["spec"]["mode"] == "review" else "claim_binding_unavailable"
        assert items[task["id"]]["placement"] == {"status": "unplaced", "reason": expected}
        assert items[task["id"]]["predecessor"] is None


@pytest.mark.parametrize("overrides", [{}, {"generation": 1}, {"delivery_sha256": "b" * 64}])
def test_review_receipt_must_match_the_delivered_generation_and_digest(overrides):
    task = _task(generation=2)
    receipt = {"id": str(uuid4()), "delivery_sha256": _DIGEST, "decision": "accept", "reviewed_at": _REVIEWED}
    task.update(state="accepted", updated_at=_REVIEWED, review={**receipt, "reason": "Private reason",
                                                               "generation": 2, **overrides})
    item, = workbench_results.list_results(_store([task]))["items"]
    assert item["delivered_at"] == _FINISHED
    assert item["review"] == (None if overrides else receipt)
    assert "Private" not in json.dumps(item)


@pytest.mark.parametrize("installed", [True, False])
def test_results_read_requires_session_and_never_wakes_agent_work(agent_work_polling, monkeypatch, installed):
    server, store = agent_work_polling
    reads, wakeups = [], []

    def transaction(role, action, *, read_only):
        reads.append((role, read_only))
        return action()

    store.query = _store([], installed=installed).query
    store.transaction = transaction
    monkeypatch.setattr(server, "_wake_agent_work", lambda: wakeups.append(True))
    assert request(server, "GET", "/api/work-results", session=False)[0].status == 403
    assert request(server, "GET", "/api/work-results?limit=1")[0].status == 400
    assert reads == []
    response, body = request(server, "GET", "/api/work-results")
    assert response.status == 200
    assert json.loads(body) == {"available": installed, "items": [], "counts": {"unplaced": 0, "supporting": 0}}
    assert reads == [("human", True)] and not wakeups


@pytest.mark.parametrize("installed", [True, False])
def test_evidence_route_reads_only_metadata_and_requires_session(agent_work_polling, installed):
    server, store = agent_work_polling
    route = "/api/work-results/evidence"
    reads, queries = [], []
    claim, check = str(uuid4()), str(uuid4())
    rows = [
        {"claim_id": claim, "matched_claim_id": matched, "recorded_claim_status": status, "graph_check_id": node,
         "evidence_id": str(uuid4()), "artifact_sha256": _DIGEST, "needs_recheck": True}
        for matched, status, node in ((claim, "open", check), (claim, "open", None), (claim, "superseded", check),
                                      (claim, "archived", None), (None, None, None))
    ]

    def query(role, statement):
        assert role == "human"
        queries.append(statement)
        if "to_regclass" in statement:
            return [{"installed": installed}]
        assert installed and "rm.evidence_foundation_status" in statement
        return rows

    def transaction(role, action, *, read_only):
        reads.append((role, read_only))
        return action()

    store.query, store.transaction = query, transaction
    assert request(server, "GET", route, session=False)[0].status == 403
    assert request(server, "GET", route + "?claim=" + claim)[0].status == 400
    assert reads == queries == []
    response, body = request(server, "GET", route)
    assert response.status == 200 and reads == [("human", True)] and len(queries) == 1 + installed
    result = json.loads(body)
    assert result["available"] is installed
    if not installed:
        assert result["items"] == [] and result["counts"] == {"attached": 0, "historical": 0, "unplaced": 0}
        return
    assert result["counts"] == {"attached": 2, "historical": 2, "unplaced": 1}
    assert [item["evidence_id"] for item in result["items"]] == [row["evidence_id"] for row in rows]
    assert all(item["needs_recheck"] for item in result["items"])
    assert [item["placement"] for item in result["items"]] == [
        {"status": "attached", "reason": "recorded_check", "node_id": "lean:" + check},
        {"status": "attached", "reason": "frozen_claim", "node_id": "goal:" + claim},
        {"status": "historical", "reason": "superseded", "node_id": None},
        {"status": "historical", "reason": "archived", "node_id": None},
        {"status": "unplaced", "reason": "frozen_claim_unavailable", "node_id": None},
    ]


def test_detail_requires_one_evidence_id_and_a_read_only_human_session(agent_work_polling):
    server, store = agent_work_polling
    path = "/api/work-results/evidence/detail"
    evidence, claim, check = uuid4(), uuid4(), uuid4()
    reads = []

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        reads.append(1)
        return action()

    def query(role, sql, *args):
        assert role == "human"
        if "to_regclass" in sql:
            return [{"installed": "rm.evidence_foundation_status" in sql}]
        if "WHERE e.id = %s" in sql:
            assert args == (evidence,)
            return [{"evidence_id": evidence, "lean_check_id": check, "claim_id": claim,
                     "contract_sha256": _DIGEST, "matched_claim_id": claim, "graph_check_id": check,
                     "recorded_claim_status": "open", "needs_recheck": True}]
        assert args == (check, evidence, claim, _DIGEST)
        return [{"statement": "Fixture proposition", "checked": {"id": str(check), "actual_type": "True"}}]

    store.query, store.transaction = query, transaction
    url = path + "?evidence=" + str(evidence)
    assert request(server, "GET", url, session=False)[0].status == 403
    for invalid in (path, path + "?evidence=bad", url + "&evidence=" + str(evidence)):
        assert request(server, "GET", invalid)[0].status == 400
    assert not reads
    response, body = request(server, "GET", url)
    assert response.status == 200 and reads == [1]
    detail = json.loads(body)
    assert detail["receipt"]["needs_recheck"] and detail["check"] == {"id": str(check), "actual_type": "True"}
    assert detail["frozen_scope"] == {"statement": "Fixture proposition"}
    assert detail["literature"] == {"available": False, "claim_sources": [], "reviews": []}
    store.query = lambda role, sql: [{"installed": False}]
    response, body = request(server, "GET", url)
    assert response.status == 200 and json.loads(body) == {"available": False, "receipt": None}


def test_placement_preview_reads_only_selected_authorized_records(agent_work_polling):
    server, store = agent_work_polling
    workspace, offer, evidence, claim = uuid4(), uuid4(), uuid4(), uuid4()
    store.workspace_id = workspace
    store.local_user = lambda: {"id": _USER}
    direction = {"claim_id": str(claim), "proof_note": None, "title": "Private Work"}
    reads = []

    def query(role, statement, *args):
        assert role == "human"
        if "to_reg" in statement:
            return [{"installed": True}]
        if "rm.read_research_offers" in statement:
            assert args == (workspace, offer)
            return [{"id": offer, "direction": direction, "inputs": [], "created_at": datetime.now(timezone.utc)}]
        assert "WHERE e.id = %s" in statement and args == (evidence,)
        return [{"evidence_id": evidence, "claim_id": claim, "contract_sha256": _DIGEST,
                 "recorded_claim_status": "open", "matched_claim_id": claim, "graph_check_id": None,
                 "needs_recheck": False}]

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        reads.append(1)
        return action()

    store.query, store.transaction = query, transaction
    server.current_source_observations = lambda: pytest.fail("An unpinned offer must not consult local sources.")
    path = "/api/work-results/placement-preview"
    url = f"{path}?offer={offer}&evidence={evidence}"
    assert request(server, "GET", url, session=False)[0].status == 403
    for invalid in (path, f"{path}?offer={offer}", url + f"&offer={offer}", url.replace(str(evidence), "bad")):
        assert request(server, "GET", invalid)[0].status == 400
    assert not reads
    response, body = request(server, "GET", url)
    result = json.loads(body)
    assert response.status == 200 and "Private Work" not in body.decode() and reads == [1]
    assert result["proposal"] == {
        "kind": "contextual_attachment", "offer_id": str(offer), "claim_id": str(claim),
        "contract_sha256": _DIGEST, "node_id": f"goal:{claim}", "evidence_id": str(evidence),
    }
    direction["claim_id"] = None
    _, body = request(server, "GET", url)
    assert json.loads(body)["placement"] == {"status": "unresolved", "reason": "offer_claim_unbound"}


@pytest.mark.parametrize("input_state,note_state,node,expected", [
    ("needs_recheck", "ready", "goal:one", ("needs_recheck", "input_changed")),
    ("source_unavailable", "ready", "goal:one", ("unresolved", "source_unavailable")),
    ("ready", "unavailable", "goal:one", ("unresolved", "proof_note_unavailable")),
    ("ready", "needs_recheck", "goal:one", ("needs_recheck", "proof_note_changed")),
    ("ready", "ready", "hypothesis:two", ("unresolved", "node_mismatch")),
])
def test_placement_requires_each_recorded_pin(input_state, note_state, node, expected):
    offer = {"claim_id": "one", "input_status": input_state, "proof_note_status": note_state,
             "proof_note": {"node_id": node}}
    receipt = {"claim_id": "one", "placement": {"status": "attached", "node_id": "goal:one"},
               "needs_recheck": False}
    assert workbench_results._contextual_placement(offer, receipt) == expected
