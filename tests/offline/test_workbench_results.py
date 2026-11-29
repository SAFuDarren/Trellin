# SPDX-License-Identifier: Apache-2.0
"""Verify the Work results projection against the authorized Agent work records."""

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
