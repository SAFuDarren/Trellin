# SPDX-License-Identifier: Apache-2.0
"""Verify the Work results projection against the authorized Agent work records."""

from datetime import datetime, timedelta, timezone
import base64
import json
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from research_multiplier.workflows import work_result_relation, workbench_agent_work, workbench_results
from tests.offline.test_workbench_server import agent_work_polling, request, server  # noqa: F401


pytestmark = pytest.mark.offline
_WORKSPACE = str(uuid4())
_USER = str(uuid4())
_DIGEST = "a" * 64
_FINISHED = "2026-01-01T12:00:00+00:00"
_REVIEWED = "2026-01-02T12:00:00+00:00"


def _task(*, mode="draft", digest=_DIGEST, generation=1, finished_at=_FINISHED, task_id=None, **scope):
    return {
        "id": task_id or str(uuid4()), "workspace_id": _WORKSPACE, "user_id": _USER,
        "generation": generation, "state": "delivered" if digest else "queued",
        "updated_at": finished_at or _FINISHED, "created_at": _FINISHED, "review": None,
        "spec": {"mode": mode, "title": "Shared title", "agent_id": str(uuid4()),
                 "agent_name": "Fixture agent", "instructions": "Private instructions", **scope},
        "attempt": {"generation": generation, "result_sha256": digest, "finished_at": finished_at if digest else None},
    }


def _store(tasks, *, installed=True, workspace_id=None, database=None):
    def query(role, statement):
        assert role == "human"
        if "rm.read_work_result_page(" in statement:
            return [{"installed": False}]
        assert "rm.list_agent_work()" in statement
        if "to_regprocedure" in statement:
            return [{"installed": installed}]
        assert installed
        return [{"result": tasks}]

    return SimpleNamespace(query=query, workspace_id=workspace_id, database=database)


def _tamper_cursor(payload):
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def test_canvas_work_results_requires_session_and_linked_projection(agent_work_polling):
    server, store = agent_work_polling
    route = "/api/project-canvas/work-results"
    reads = []

    def transaction(role, action, *, read_only):
        reads.append((role, read_only))
        return action()

    def query(role, sql):
        assert role == "human" and "to_regprocedure('rm.read_work_result_linked_page" in sql
        return [{"linked": False}]

    store.transaction, store.query, store.workspace_id = transaction, query, _WORKSPACE
    assert request(server, "GET", route, session=False)[0].status == 403
    for suffix in ("?workspace=any", "?limit=101", "?limit=1&limit=1", "?cursor="):
        assert request(server, "GET", route + suffix)[0].status == 400
    assert not reads
    for kind, scope in (("results", _WORKSPACE), ("canvas_work_results", str(uuid4()))):
        cursor = workbench_results._encode_cursor(kind, scope, _FINISHED, uuid4())
        response, body = request(server, "GET", route + "?cursor=" + cursor)
        assert response.status == 400 and json.loads(body)["error"] == "results.invalid_cursor"
    response, body = request(server, "GET", route + "?limit=3")
    assert response.status == 200
    assert json.loads(body) == {"available": False, "counts": {}, "items": [],
                                "page": {"limit": 3, "has_more": False, "next_cursor": None}}
    assert reads == [("human", True)] * 3


@pytest.mark.parametrize("change", [
    {"kind": "other"}, {"kind": []}, {"summary": []}, {"body": None}, {"checks": None}, {"checks": [1]},
])
def test_delivery_requires_renderable_persisted_fields_and_preserves_squad_extensions(monkeypatch, change):
    task = _task(context_sha256=_DIGEST)
    delivery = {"kind": "review", "body": "A review.", "summary": "Reviewed", "checks": [], "decision": "return"}
    monkeypatch.setattr(workbench_agent_work, "_artifacts", lambda: None)
    monkeypatch.setattr(workbench_agent_work, "read_delivery", lambda *_: json.dumps(delivery))
    assert workbench_agent_work._delivery(task) == delivery
    delivery.update(change)
    with pytest.raises(workbench_agent_work.AgentWorkError, match="agentWork.deliveryUnavailable"):
        workbench_agent_work._delivery(task)


def test_old_page_keeps_archived_review_and_rejects_an_unrelated_or_invalid_predecessor():
    archived = str(uuid4())
    draft = {**_task(), "workspace_id": archived, "archived_workspace_id": archived}
    linked = {**_task(mode="review", predecessor_id=draft["id"], predecessor_sha256=_DIGEST),
              "workspace_id": archived, "archived_workspace_id": archived}
    unrelated = _task(mode="review", predecessor_id=draft["id"], predecessor_sha256=_DIGEST)
    malformed = {**linked, "id": str(uuid4()), "spec": {**linked["spec"], "predecessor_id": "urn:uuid:" + draft["id"]}}
    snapshot = workbench_results.list_results(_store([draft, linked, unrelated, malformed]))
    rows = {item["task_id"]: item for item in snapshot["items"]}
    assert snapshot["counts"] == {"historical": 3, "supporting": 0, "unplaced": 1}
    assert rows[linked["id"]]["predecessor"]["task_id"] == draft["id"]
    for item in (draft, linked, malformed):
        assert rows[item["id"]]["archived_workspace_id"] == archived
        assert rows[item["id"]]["placement"] == {"status": "historical", "reason": "archived_delivery"}
    assert rows[unrelated["id"]]["placement"] == {"status": "unplaced", "reason": "predecessor_unavailable"}
    assert rows[unrelated["id"]]["predecessor"] is rows[malformed["id"]]["predecessor"] is None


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
    assert snapshot["page"] == {"limit": 50, "has_more": False, "next_cursor": None}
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
    for invalid in (
        "/api/work-results?limit=0",
        "/api/work-results?limit=-1",
        "/api/work-results?limit=101",
        "/api/work-results?limit=abc",
        "/api/work-results?limit=",
        "/api/work-results?limit=1&limit=2",
        "/api/work-results?cursor=",
        "/api/work-results?cursor=a&cursor=b",
        "/api/work-results?unknown=1",
    ):
        resp, err = request(server, "GET", invalid)
        assert resp.status == 400
        assert json.loads(err)["error"] in {"results.invalid_limit", "results.invalid_cursor"}
    assert reads == []
    response, body = request(server, "GET", "/api/work-results")
    assert response.status == 200
    assert json.loads(body) == {
        "available": installed,
        "items": [],
        "counts": {"unplaced": 0, "supporting": 0},
        "page": {"limit": 50, "has_more": False, "next_cursor": None},
    }
    limited_resp, limited_body = request(server, "GET", "/api/work-results?limit=100")
    assert limited_resp.status == 200
    assert json.loads(limited_body)["page"] == {"limit": 100, "has_more": False, "next_cursor": None}
    assert reads == [("human", True), ("human", True)] and not wakeups


@pytest.mark.parametrize("installed", [True, False])
def test_evidence_route_reads_only_metadata_and_requires_session(agent_work_polling, installed):
    server, store = agent_work_polling
    route = "/api/work-results/evidence"
    reads, queries = [], []
    claim, check = str(uuid4()), str(uuid4())
    issued_at = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
    rows = [
        {"claim_id": claim, "matched_claim_id": matched, "recorded_claim_status": status, "graph_check_id": node,
         "evidence_id": str(uuid4()), "artifact_sha256": _DIGEST, "needs_recheck": True, "issued_at": issued_at,
         "_total_attached": 2, "_total_historical": 2, "_total_unplaced": 1}
        for matched, status, node in ((claim, "open", check), (claim, "open", None), (claim, "superseded", check),
                                      (claim, "archived", None), (None, None, None))
    ]

    def query(role, statement, *args):
        assert role == "human"
        queries.append((statement, args))
        if "to_regclass" in statement:
            assert args == ()
            return [{"installed": installed}]
        assert installed and "rm.evidence_foundation_status" in statement
        assert args == (None, None, None, None, 51)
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
    assert result["page"] == {"limit": 50, "has_more": False, "next_cursor": None}
    if not installed:
        assert result["items"] == [] and result["counts"] == {"attached": 0, "historical": 0, "unplaced": 0}
        return
    assert result["counts"] == {"attached": 2, "historical": 2, "unplaced": 1}
    assert [item["evidence_id"] for item in result["items"]] == [row["evidence_id"] for row in rows]
    assert all(item["needs_recheck"] for item in result["items"])
    assert all("_total_attached" not in item and "_total_historical" not in item and "_total_unplaced" not in item
               for item in result["items"])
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


def test_delivery_placement_uses_bound_goal_without_guessing_a_claim():
    claim = uuid4()

    def query(role, statement, identifier):
        assert role == "human" and "rm.claim_foundation_status" in statement and identifier == claim
        return [{"contract_sha256": _DIGEST, "recorded_status": "open", "status": "open"}]

    store = SimpleNamespace(query=query)
    direction = {"claim_id": str(claim), "proof_note": None}
    offer = {"direction": direction, "input_status": "ready"}
    assert workbench_results._delivery_map_target(store, offer) == (
        "candidate", "recorded_claim",
        {"claim_id": str(claim), "contract_sha256": _DIGEST, "node_id": f"goal:{claim}"},
    )
    direction["claim_id"] = None
    assert workbench_results._delivery_map_target(store, offer) == ("unresolved", "offer_claim_unbound", None)


@pytest.mark.parametrize("raw,expected", [(None, 50), (1, 1), (50, 50), (100, 100), ("1", 1), ("100", 100)])
def test_parse_page_limit_accepts_bounded_positive_integers(raw, expected):
    assert workbench_results.parse_page_limit(raw) == expected


@pytest.mark.parametrize("raw", [True, False, 0, -1, 101, 1.5, "", "0", "-1", "101", "abc", " 10", "10 ", "+10", "²"])
def test_parse_page_limit_rejects_invalid_values(raw):
    with pytest.raises(workbench_results.ResultsError, match=r"^results\.invalid_limit$"):
        workbench_results.parse_page_limit(raw)


def test_results_pagination_ties_inserts_replay_and_cursor_isolation():
    workspace_a, workspace_b = uuid4(), uuid4()
    base = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
    tie_ids = sorted(str(uuid4()) for _ in range(4))
    tasks = []
    for index in range(1, 49):
        tasks.append(_task(finished_at=(base + timedelta(minutes=index)).isoformat()))
    for tid in reversed(tie_ids):
        tasks.append(_task(task_id=tid, finished_at=base.isoformat()))
    for index in range(1, 13):
        tasks.append(_task(finished_at=(base - timedelta(minutes=index)).isoformat()))
    tasks.append(_task(finished_at=None))
    tasks[-1]["attempt"]["finished_at"] = None
    tasks.append(_task(digest=None))

    store_a = _store(tasks, workspace_id=workspace_a)
    page1 = workbench_results.list_results(store_a)
    assert page1["page"]["limit"] == 50 and page1["page"]["has_more"] is True
    assert page1["page"]["next_cursor"]
    assert len(page1["items"]) == 50
    assert page1["counts"] == {"unplaced": 65, "supporting": 0}

    # Insert a newer delivery between pages; page 2 must neither skip nor duplicate.
    tasks.insert(0, _task(finished_at=(base + timedelta(days=1)).isoformat()))
    replayed_store = _store(tasks, workspace_id=workspace_a)
    page2 = workbench_results.list_results(replayed_store, cursor=page1["page"]["next_cursor"])
    assert page2["page"]["limit"] == 50 and page2["page"]["has_more"] is False and page2["page"]["next_cursor"] is None
    assert page2["counts"] == {"unplaced": 66, "supporting": 0}
    assert len(page2["items"]) == 15
    assert workbench_results.list_results(replayed_store, cursor=page1["page"]["next_cursor"]) == page2

    combined = page1["items"] + page2["items"]
    assert len({item["task_id"] for item in combined}) == 65
    assert combined[-1]["delivered_at"] is None
    tie_positions = [item["task_id"] for item in combined if item["delivered_at"] == base.isoformat()]
    assert tie_positions == tie_ids

    store_b = _store(tasks, workspace_id=workspace_b)
    with pytest.raises(workbench_results.ResultsError, match=r"^results\.invalid_cursor$"):
        workbench_results.list_results(store_b, cursor=page1["page"]["next_cursor"])

    evidence_cursor = workbench_results._encode_cursor("evidence", str(workspace_a), base, uuid4())
    with pytest.raises(workbench_results.ResultsError, match=r"^results\.invalid_cursor$"):
        workbench_results.list_results(store_a, cursor=evidence_cursor)


@pytest.mark.parametrize("bad_cursor", [
    "",
    "a" * 513,
    "not_valid_json!",
    "a",
    base64.urlsafe_b64encode(b"not-json").decode("ascii").rstrip("="),
    _tamper_cursor({"v": 2, "k": "evidence", "w": "", "t": _FINISHED, "id": str(uuid4())}),
    _tamper_cursor({"v": True, "k": "evidence", "w": "", "t": _FINISHED, "id": str(uuid4())}),
    _tamper_cursor({"v": 1, "k": "results", "w": "", "t": _FINISHED, "id": str(uuid4())}),
    _tamper_cursor({"v": 1, "k": "evidence", "w": "other", "t": _FINISHED, "id": str(uuid4())}),
    _tamper_cursor({"v": 1, "k": "evidence", "w": "", "t": None, "id": str(uuid4())}),
    _tamper_cursor({"v": 1, "k": "evidence", "w": "", "t": "2026-01-01T12:00:00", "id": str(uuid4())}),
    _tamper_cursor({"v": 1, "k": "evidence", "w": "", "t": "2026-01-01", "id": str(uuid4())}),
    _tamper_cursor({"v": 1, "k": "evidence", "w": "", "t": _FINISHED, "id": "not-a-uuid"}),
    _tamper_cursor({"v": 1, "k": "evidence", "w": "", "t": _FINISHED, "id": str(uuid4()), "extra": 1}),
])
def test_decode_cursor_rejects_malformed_wrong_kind_and_cross_scope(bad_cursor):
    with pytest.raises(workbench_results.ResultsError, match=r"^results\.invalid_cursor$"):
        workbench_results._decode_cursor(bad_cursor, "evidence", "")


def test_result_detail_route_and_bounds(agent_work_polling, monkeypatch):
    server, store = agent_work_polling
    workspace = uuid4()
    store.workspace_id = workspace
    draft = _task(generation=2)
    review = _task(mode="review", predecessor_id=draft["id"], predecessor_sha256=_DIGEST)
    stale = _task(mode="review", predecessor_id=draft["id"], predecessor_sha256="b" * 64)
    hidden = _task(mode="review", predecessor_id=str(uuid4()), predecessor_sha256=_DIGEST)
    queued = _task(digest=None)
    tasks = {UUID(task["id"]): task for task in (draft, review, stale, hidden, queued)}
    reads, queries = [], []
    installed = True
    origin_run = None

    def query(role, statement, *params):
        assert role == "human"
        if "to_regprocedure" in statement:
            assert not params
            if "rm.read_agent_work_squad_origins" in statement:
                return [{"result": bool(origin_run)}]
            if "rm.read_work_result_task_placement(uuid)" in statement:
                return [{"installed": False}]
            assert "rm.list_agent_work()" in statement
            return [{"installed": installed}]
        if "rm.read_agent_work_squad_origins" in statement:
            return [{"result": {draft["id"]: {"run_id": str(origin_run), "stage": "execute"}}}]
        if "rm.read_squad_run" in statement:
            assert params == (origin_run,)
            return [{"result": None}]
        assert statement == "SELECT rm.read_agent_work(%s) AS result"
        task_id, = params
        queries.append(task_id)
        return [{"result": tasks.get(task_id)}]

    def transaction(role, action, *, read_only):
        assert role == "human" and read_only
        reads.append(1)
        return action()

    store.query = query
    store.transaction = transaction

    path = "/api/work-results/detail"
    url = f"{path}?task={review['id']}"
    assert request(server, "GET", url, session=False)[0].status == 403
    for invalid in (path, f"{path}?task=bad", f"{url}&task={review['id']}"):
        assert request(server, "GET", invalid)[0].status == 400
    assert not reads and not queries

    resp, body = request(server, "GET", url)
    assert resp.status == 200 and reads == [1]
    payload = json.loads(body)
    assert payload["available"] is True and payload["original_available"] is False
    assert payload["item"]["task_id"] == review["id"]
    assert payload["item"]["predecessor"] == {
        "task_id": draft["id"], "generation": 2, "delivery_sha256": _DIGEST,
    }
    assert queries == [UUID(review["id"]), UUID(draft["id"])]

    queries.clear()
    assert request(server, "GET", f"{path}?task={draft['id']}")[0].status == 200
    assert queries == [UUID(draft["id"])]

    with monkeypatch.context() as artifacts:
        artifacts.setattr(workbench_results.workbench_agent_work, "_delivery", lambda task: {})
        draft_url = f"{path}?task={draft['id']}"
        _, body = request(server, "GET", draft_url)
        detail = {"available": True, "item": workbench_results._result(draft, {}), "original_available": True}
        assert json.loads(body) == detail
        origin_run = uuid4()
        response, body = request(server, "GET", draft_url)
        assert response.status == 200
        assert json.loads(body) == detail
        origin_run = None

    for task in (stale, hidden):
        queries.clear()
        response, body = request(server, "GET", f"{path}?task={task['id']}")
        assert response.status == 200
        item = json.loads(body)["item"]
        assert item["placement"] == {"status": "unplaced", "reason": "predecessor_unavailable"}
        assert item["predecessor"] is None
        assert queries == [UUID(task["id"]), UUID(task["spec"]["predecessor_id"])]

    assert request(server, "GET", f"{path}?task={queued['id']}")[0].status == 404
    assert request(server, "GET", f"{path}?task={uuid4()}")[0].status == 404

    installed = False
    queries.clear()
    unavailable_resp, unavailable_body = request(server, "GET", url)
    assert unavailable_resp.status == 200
    assert json.loads(unavailable_body) == {"available": False, "item": None}
    assert not queries


def test_list_evidence_pagination_empty_page_counts_and_cursor_validation(agent_work_polling):
    server, store = agent_work_polling
    workspace_a, workspace_b = uuid4(), uuid4()
    store.workspace_id = workspace_a
    claim = str(uuid4())
    t1 = datetime(2026, 2, 1, 12, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 2, 1, 11, 0, tzinfo=timezone.utc)
    e1, e2, e3 = uuid4(), uuid4(), uuid4()
    sql_calls = []

    def row_for(eid, issued):
        return {
            "evidence_id": eid, "claim_id": claim, "contract_sha256": _DIGEST, "issuance_sha256": _DIGEST,
            "issued_at": issued, "kind": "numeric", "verdict": "inconclusive", "diff_status": "undetermined",
            "review_status": "pending", "needs_recheck": False, "artifact_sha256": _DIGEST,
            "attempt_id": str(uuid4()), "audit_attempt_id": None, "verification_attempt_id": None,
            "verifier_name": "fixture", "verifier_version": "1", "lean_check_id": None,
            "recorded_claim_status": "open", "matched_claim_id": claim, "review_id": None,
            "reviewed_by": None, "reviewed_at": None, "graph_check_id": None,
            "_total_attached": 2, "_total_historical": 1, "_total_unplaced": 0,
        }

    mode = {"case": "page1", "installed": True}

    def query(role, statement, *args):
        assert role == "human"
        if "to_regclass" in statement:
            return [{"installed": mode["installed"]}]
        sql_calls.append(args)
        if mode["case"] == "page1":
            return [row_for(e1, t1), row_for(e2, t1), row_for(e3, t2)]
        return [{
            "evidence_id": None, "_total_attached": 2, "_total_historical": 1, "_total_unplaced": 0,
        }]

    store.query = query
    store.transaction = lambda role, action, *, read_only: action()

    for bad in (
        "/api/work-results/evidence?limit=0",
        "/api/work-results/evidence?limit=101",
        "/api/work-results/evidence?limit=abc",
        "/api/work-results/evidence?limit=2&limit=3",
        "/api/work-results/evidence?extra=1",
    ):
        resp, body = request(server, "GET", bad)
        assert resp.status == 400 and json.loads(body)["error"] == "results.invalid_limit"

    resp1, body1 = request(server, "GET", "/api/work-results/evidence?limit=2")
    assert resp1.status == 200
    data1 = json.loads(body1)
    assert len(data1["items"]) == 2
    assert data1["counts"] == {"attached": 2, "historical": 1, "unplaced": 0}
    assert data1["page"]["limit"] == 2 and data1["page"]["has_more"] is True
    cursor1 = data1["page"]["next_cursor"]
    assert cursor1 and sql_calls[-1] == (None, None, None, None, 3)

    mode["case"] = "empty"
    resp2, body2 = request(server, "GET", f"/api/work-results/evidence?limit=2&cursor={cursor1}")
    assert resp2.status == 200
    data2 = json.loads(body2)
    assert data2 == {
        "available": True,
        "items": [],
        "counts": {"attached": 2, "historical": 1, "unplaced": 0},
        "page": {"limit": 2, "has_more": False, "next_cursor": None},
    }
    assert sql_calls[-1] == (t1, t1, t1, e2, 3)

    results_cursor = workbench_results._encode_cursor("results", str(workspace_a), t1, e1)
    bad_kind_resp, bad_kind_body = request(server, "GET", f"/api/work-results/evidence?cursor={results_cursor}")
    assert bad_kind_resp.status == 400 and json.loads(bad_kind_body)["error"] == "results.invalid_cursor"

    store.workspace_id = workspace_b
    cross_resp, cross_body = request(server, "GET", f"/api/work-results/evidence?cursor={cursor1}")
    assert cross_resp.status == 400 and json.loads(cross_body)["error"] == "results.invalid_cursor"

    mode["installed"] = False
    cross_uninstalled, cross_uninstalled_body = request(
        server, "GET", f"/api/work-results/evidence?cursor={cursor1}",
    )
    assert cross_uninstalled.status == 400
    assert json.loads(cross_uninstalled_body)["error"] == "results.invalid_cursor"



def test_squad_results_keeps_missing_and_mismatched_work_as_unplaced(monkeypatch):
    task = _task(generation=2)
    step = {
        "task_id": task["id"], "generation": 1, "result_sha256": _DIGEST, "stage": "execute",
        "verdict": None, "predecessor_id": None, "predecessor_sha256": None,
    }
    run = {"id": str(uuid4()), "offer_id": str(uuid4()), "workspace_id": _WORKSPACE, "user_id": _USER,
           "state": "ready", "stage": "review", "outcome": None, "steps": [step]}
    monkeypatch.setattr(workbench_results.workbench_squad_runs, "read_run", lambda *_: {"run": run})

    def query(role, statement, identifiers):
        assert role == "human" and "rm.read_agent_work" in statement
        assert identifiers == [UUID(task["id"])]
        return [{"result": task}]

    store = SimpleNamespace(query=query)
    for variant in (task, {**_task(task_id=task["id"]), "user_id": str(uuid4())}):
        task = variant
        projection = workbench_results.squad_results(store, UUID(run["id"]))
        item, = projection["items"]
        assert item["generation"] == 1 and item["delivery_sha256"] == _DIGEST
        assert item["placement"] == {"status": "unplaced", "reason": "delivery_record_unavailable"}
        assert item["status"] == "unavailable" and item["predecessor"] is None
        assert projection["final_delivery"] is None


def test_squad_results_requires_exact_run_and_handles_older_database(agent_work_polling):
    server, store = agent_work_polling
    url = "/api/work-results/squad-run"

    def query(role, statement):
        assert role == "human" and "to_regprocedure('rm.read_squad_run(uuid)')" in statement
        return [{"ok": False}]

    store.query = query
    store.transaction = lambda _role, action, *, read_only: action()
    assert request(server, "GET", f"{url}?run={uuid4()}", session=False)[0].status == 403
    assert request(server, "GET", url)[0].status == 400
    assert request(server, "GET", f"{url}?run={uuid4()}&task={uuid4()}")[0].status == 400
    response, payload = request(server, "GET", f"{url}?run={uuid4()}")
    assert response.status == 200
    assert json.loads(payload) == {
        "available": False, "run": None, "items": [], "final_delivery": None, "accepting_review": None,
    }
    placement_url = "/api/work-results/delivery-placement-preview"
    assert request(server, "GET", f"{placement_url}?run={uuid4()}", session=False)[0].status == 403
    assert request(server, "GET", f"{placement_url}?run=invalid")[0].status == 400
    response, payload = request(server, "GET", f"{placement_url}?run={uuid4()}")
    assert response.status == 200
    assert json.loads(payload) == {
        "available": False, "run": None, "delivery": None, "accepting_review": None, "proposal": None,
        "placement": {"status": "unresolved", "reason": "storage_unavailable"},
        "formal_verification": "not_recorded", "adoption": "not_recorded",
    }


def test_squad_final_receipts_accept_the_exact_first_delivery_without_rework():
    first, review = str(uuid4()), str(uuid4())
    steps = [
        {"stage": "execute", "task_id": first, "result_sha256": _DIGEST},
        {"stage": "review", "task_id": review, "result_sha256": "b" * 64, "verdict": "accept",
         "predecessor_id": first, "predecessor_sha256": _DIGEST},
    ]
    run = {"state": "completed", "stage": "report", "outcome": "passed", "steps": steps}
    assert workbench_results.workbench_squad_runs.accepted_delivery_steps(run) == tuple(steps)
    steps[1]["predecessor_sha256"] = "c" * 64
    assert workbench_results.workbench_squad_runs.accepted_delivery_steps(run) is None


def test_delivery_placement_withholds_pins_and_token_for_a_different_sql_input_basis(monkeypatch):
    run_id = uuid4()
    pin = {"source_id": _WORKSPACE, "reference_id": str(uuid4()), "sha256": _DIGEST}
    basis = {"proposal": {"kind": "contextual_attachment", "delivery": {"task_id": "draft"}},
             "accepting_review": {"task_id": "review"}, "inputs": [pin]}
    preview = {
        "available": True, "proposal": basis["proposal"], "accepting_review": basis["accepting_review"],
        "placement": {"status": "candidate", "reason": "recorded_claim"},
    }
    sql_record = {"candidate": basis, "decision": None, "proposal_sha256": "b" * 64}
    monkeypatch.setattr(workbench_results, "_delivery_placement_preview", lambda *_, **kwargs: (preview.copy(), basis))
    monkeypatch.setattr(workbench_results, "_placement_installed", lambda _: True)
    monkeypatch.setattr(workbench_results, "_read_placement", lambda *_, candidate: sql_record)

    exact = workbench_results.delivery_placement(None, run_id, None)
    assert exact["candidate_inputs"] == [pin]
    assert exact["proposal_sha256"] == sql_record["proposal_sha256"]

    sql_record["candidate"] = {**basis, "inputs": [{**pin, "sha256": "0" * 64}]}
    mismatched = workbench_results.delivery_placement(None, run_id, None)
    assert mismatched["proposal"] == exact["proposal"]
    assert mismatched["proposal_sha256"] is None and "candidate_inputs" not in mismatched
    action = {"run_id": str(run_id), "action_id": str(uuid4()), "decision": "attach",
              "proposal_sha256": exact["proposal_sha256"]}
    with pytest.raises(workbench_results.AgentWorkError, match="agentWork.stale"):
        workbench_results.decide_delivery_placement(None, action, None, None)

@pytest.mark.parametrize("case", [
    "prose", "fenced", "duplicate", "extra", "wrong-kind", "wrong-version", "bool-version",
    "bad-id", "bad-digest", "self", "blank-reason", "wrong-review", "wrong-target", "non-draft",
])
def test_claim_dependency_abstains_before_any_lookup_on_ambiguous_delivery(case):
    dependent, required = str(uuid4()), str(uuid4())
    endpoint = {"claim_id": required, "contract_sha256": _DIGEST}
    doc = {"type": "trellin.claim-dependency", "version": 1, "prerequisite": endpoint, "reason": "Uses the bound."}
    if case in {"wrong-kind", "wrong-version", "bool-version", "extra", "blank-reason"}:
        doc.update({"wrong-kind": {"type": "trellin.scope-premise"}, "wrong-version": {"version": 2},
                    "bool-version": {"version": True}, "extra": {"dependent": required},
                    "blank-reason": {"reason": " "}}[case])
    if case in {"bad-id", "bad-digest", "self"}:
        endpoint.update({"bad-id": {"claim_id": "invalid"}, "bad-digest": {"contract_sha256": 42},
                         "self": {"claim_id": dependent}}[case])
    body = json.dumps(doc)
    if case == "prose":
        body = "Consider " + required
    elif case == "fenced":
        body = "```json\n" + body + "\n```"
    elif case == "duplicate":
        body = body.replace('"version": 1', '"version": 2, "version": 1')
    target = {"claim_id": dependent, "node_id": ("item:" if case == "wrong-target" else "goal:") + dependent}
    basis = {"proposal": {"delivery": {"task_id": "draft"}, "target": target}, "accepting_review": {"task_id": "review"}}
    outputs = {"draft": {"kind": "review" if case == "non-draft" else "draft", "body": body},
               "review": {"kind": "review", "decision": "return" if case == "wrong-review" else "accept"}}
    assert work_result_relation.preview(None, basis, outputs) is None
