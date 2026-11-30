# SPDX-License-Identifier: Apache-2.0
"""Exercise the real role, dispatch, submission and review boundaries on disposable PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.migrate import upgrade
from research_multiplier.workflows.workbench_squads import _resolve
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_agent_work import CLAIM, FINISH, READ, RETRY, SUBMIT, bind, spec, value
from tests.postgres.test_research_issues import DIRECTION, OFFER


pytestmark = pytest.mark.postgres
APPROVE = "SELECT rm.approve_squad_run(%s,%s,%s)"
BEGIN = "SELECT rm.begin_squad_step(%s,%s,%s,60,%s,%s)"
SEND = "SELECT rm.submit_squad_step(%s,%s,%s,%s)"
FINISH_STEP = "SELECT rm.finish_squad_step(%s,%s,%s,%s,%s,%s,%s)"
BLOCK = "SELECT rm.block_squad_run(%s,%s,%s,%s)"
READ_RUN = "SELECT rm.read_squad_run(%s)"
DUE = "SELECT rm.due_squad_runs(10)"
WAKE = "SELECT rm.next_squad_wakeup()"
CONTEXT = "a" * 64
BILLING_ROUTE = {"provider": "fixture", "model": "fixture", "family": "fixture",
                 "endpoint": "https://primary.invalid", "adapter": None, "binary": None}


def authorization(human, workspace):
    from psycopg.types.json import Jsonb

    offer_id = uuid4()
    direction = {**DIRECTION, "claim_id": None, "proof_note": None}
    value(human, OFFER, workspace, offer_id, Jsonb(direction), Jsonb([]))
    roles = ["executor", "reviewer"]
    profiles = [{"id": str(uuid4()), "name": role, "revision": 1, "connection_id": str(uuid4())} for role in roles]
    connections = [{"id": p["connection_id"], "fingerprint": fingerprint(p["id"]), "status": "connected"}
                   for p in profiles]
    squad = {"id": str(uuid4()), "name": "Example", "revision": 1, "template_id": "execute-and-review",
             "template_version": 1, **{r + "_id": p["id"] for r, p in zip(roles, profiles, strict=True)}}
    plan = _resolve(str(workspace), squad, {"id": str(offer_id), "direction": direction, "inputs": []},
                    profiles, connections)["plan"]
    run_id = uuid4()
    scopes = {
        role: {
            "agent_id": p["id"], "agent_revision": 1, "agent_name": role,
            "connection": {"id": c["id"], "fingerprint": c["fingerprint"], "provider": "fixture", "model": "fixture"},
            "mode": "draft" if role == "executor" else "review",
            "execution_version": 1, "receipt_version": 1,
            "tools": ["read_work", "read_input_pins", "read_delivery"],
            "request_sha256": fingerprint([str(run_id), role]),
            "billing_route_sha256": fingerprint(BILLING_ROUTE),
            "instructions": direction["deliverable"], "criteria": direction["acceptance_criteria"],
            "title": direction["title"], "external": False,
            "limits": {"wall_seconds": 30, "max_output_tokens": 250, "output_token_limit_enforced": True},
        }
        for role, p, c in zip(roles, profiles, connections, strict=True)
    }
    return run_id, plan, scopes


@pytest.fixture
def project():
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0085")
        with (
            project_logins(dsn) as logins,
            psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
            psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler,
            psycopg.connect(dsn, autocommit=True) as owner,
        ):
            workspace, _ = bind(human)
            old_id, old_worker = uuid4(), uuid4()
            value(human, SUBMIT, old_id, spec())
            value(scheduler, CLAIM, old_worker, 60)
            old = value(scheduler, FINISH, old_id, 1, old_worker, "e" * 64, None)
            upgrade(dsn)
            assert value(human, READ, old_id) == old
            assert value(scheduler, DUE) == []
            yield workspace, logins, owner, human, scheduler
            assert value(human, READ, old_id) == old


def test_automatic_exact_handoffs_and_one_report(project):
    import psycopg
    from psycopg.types.json import Jsonb

    workspace, logins, _, human, scheduler = project
    run_id, plan, scopes = authorization(human, workspace)
    request = (run_id, Jsonb(plan), Jsonb(scopes))
    bad_scope = {**scopes, "executor": {**scopes["executor"], "billing_route_sha256": "invalid"}}
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        value(human, APPROVE, run_id, Jsonb(plan), Jsonb(bad_scope))
    approved = value(human, APPROVE, *request)
    assert value(human, APPROVE, *request) == approved
    with pytest.raises(psycopg.errors.UniqueViolation):
        value(human, APPROVE, uuid4(), Jsonb(plan), Jsonb(scopes))
    assert value(scheduler, DUE) == [approved]
    assert value(scheduler, WAKE) == 0
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        value(scheduler, APPROVE, *request)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        value(human, DUE)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        value(scheduler, SUBMIT, uuid4(), spec())

    previous = previous_id = None
    alternate_route = {**BILLING_ROUTE, "endpoint": "https://alternate.invalid"}
    value(human, "SELECT rm.set_project_model_limit(%s,%s,%s)", 50, "researcher", "Test run allowance")
    for route in (BILLING_ROUTE, alternate_route):
        value(human, "SELECT rm.set_project_model_tariff(%s,%s,%s,%s,%s,%s,%s)",
              fingerprint(route), Jsonb(route), 10, 1000, 250, "researcher", "Test rate")
    for index, (stage, verdict) in enumerate([("execute", None), ("review", "return"),
                                              ("rework", None), ("review-rework", "accept")], 1):
        # Two independently authenticated scheduler sessions race on one logical transition.
        barrier = Barrier(2, timeout=10)

        def lease(worker):
            with psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as contender:
                barrier.wait()
                return worker, value(contender, BEGIN, run_id, stage, worker, CONTEXT, previous)

        if previous:
            assert value(scheduler, BEGIN, run_id, stage, uuid4(), CONTEXT, "0" * 64) is None
        with ThreadPoolExecutor(max_workers=2) as pool:
            leases = list(pool.map(lease, (uuid4(), uuid4())))
        [(worker, task)] = [(w, t) for w, t in leases if t is not None]
        task_id = task["id"]
        assert task["spec"]["agent_id"] == scopes["executor" if index % 2 else "reviewer"]["agent_id"]
        assert task["spec"].get("predecessor_sha256") == previous
        assert task["spec"].get("predecessor_id") == previous_id
        assert value(scheduler, CLAIM, uuid4(), 60) is None
        with pytest.raises(psycopg.errors.CheckViolation):
            value(scheduler, SEND, run_id, stage, worker, None)
        dispatch_count = "SELECT count(*) FROM rm.project_model_dispatches"
        reservations_before = value(human, dispatch_count)
        with pytest.raises(psycopg.errors.CheckViolation), scheduler.transaction():
            other = value(scheduler, "SELECT rm.reserve_project_model(%s,%s,%s,%s,%s)",
                          fingerprint(alternate_route), "agent_work", 700, 250, True)
            value(scheduler, SEND, run_id, stage, worker, other)
        assert value(human, dispatch_count) == reservations_before
        with scheduler.transaction():
            reservation = value(scheduler, "SELECT rm.reserve_project_model(%s,%s,%s,%s,%s)",
                                fingerprint(BILLING_ROUTE), "agent_work", 700, 250, True)
            assert value(scheduler, SEND, run_id, stage, worker, reservation) is True
        assert value(human, dispatch_count) == reservations_before + 1
        assert value(scheduler, SEND, run_id, stage, worker, reservation) is False
        delivery = str(index) * 64
        with pytest.raises(psycopg.errors.CheckViolation):
            value(scheduler, FINISH, task_id, 1, worker, delivery, None)
        usage = Jsonb({"input_tokens": None, "output_tokens": 10, "request_id": "fixture",
                       "reservation_id": str(reservation)})
        receipt = (run_id, stage, worker, delivery, None, verdict, usage)
        done = value(scheduler, FINISH_STEP, *receipt)
        assert value(scheduler, FINISH_STEP, *receipt) == done
        assert value(human, READ, task_id)["attempt"]["result_sha256"] == delivery
        previous, previous_id = delivery, task_id
    assert done["outcome"] == "passed" and done["stage"] == "report"
    assert done["state"] == "completed" and len(done["steps"]) == 4
    assert value(scheduler, DUE) == [] and value(scheduler, WAKE) is None
    assert value(human, "SELECT rm.list_squad_runs(%s)", plan["offer"]["id"]) == [done]
    reports = human.execute("""
        SELECT data FROM rm.read_workspace_events(%s,0,200)
        WHERE type = 'squad.changed' AND subject_id = %s AND data->>'stage' = 'report'
    """, (workspace, plan["offer"]["id"])).fetchall()
    assert len(reports) == 1
    # Ordinary Agent review and human acceptance remain distinct ledgers.
    assert value(human, READ, previous_id)["review"] is None


def test_safe_lease_recovery_and_uncertain_submission(project):
    import psycopg
    from psycopg.types.json import Jsonb

    workspace, _, owner, human, scheduler = project
    run_id, plan, scopes = authorization(human, workspace)
    value(human, APPROVE, run_id, Jsonb(plan), Jsonb(scopes))
    worker, recovered = uuid4(), uuid4()
    original = value(scheduler, BEGIN, run_id, "execute", worker, CONTEXT, None)
    owner.execute("UPDATE rm.squad_run_steps SET expires_at=clock_timestamp() WHERE run_id=%s", (run_id,))
    assert value(scheduler, WAKE) == 0
    assert value(scheduler, DUE)[0]["steps"][0]["submitted_at"] is None
    with pytest.raises(psycopg.errors.CheckViolation):
        value(scheduler, BEGIN, run_id, "execute", recovered, "b" * 64, None)
    reopened = value(scheduler, BEGIN, run_id, "execute", recovered, CONTEXT, None)
    assert original["id"] == reopened["id"] and original["generation"] == reopened["generation"] == 1
    assert not value(scheduler, SEND, run_id, "execute", worker, None)
    assert value(scheduler, SEND, run_id, "execute", recovered, None)
    owner.execute("UPDATE rm.squad_run_steps SET expires_at=clock_timestamp() WHERE run_id=%s", (run_id,))
    assert value(scheduler, DUE)[0]["steps"][0]["submitted_at"] is not None
    assert value(scheduler, BEGIN, run_id, "execute", uuid4(), CONTEXT, None) is None
    owner.execute("UPDATE rm.agent_work_attempts SET expires_at=clock_timestamp() WHERE task_id=%s", (original["id"],))
    assert value(scheduler, CLAIM, uuid4(), 60) is None
    classified = value(human, READ, original["id"])["attempt"]
    assert classified["error"] == "submission_unknown" and classified["finished_at"] is not None
    blocked = value(scheduler, BLOCK, run_id, "execute", "submission_unknown", uuid4())
    assert blocked["state"] == "blocked" and blocked["outcome"] == "submission_unknown"
    assert value(human, READ, original["id"])["attempt"] == classified
    decision, = value(human, "SELECT rm.squad_run_decisions(10)")
    assert decision["offer_id"] == plan["offer"]["id"] and decision["outcome"] == blocked["outcome"]
    new_id = uuid4()
    with pytest.raises(psycopg.errors.CheckViolation):
        value(human, APPROVE, new_id, Jsonb(plan), Jsonb(scopes))
    ack = "SELECT rm.acknowledge_squad_uncertainty(%s,%s,%s)"
    arguments = (run_id, original["id"], "Checked the synthetic provider record before replacing the call.")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        value(scheduler, ack, *arguments)
    with pytest.raises(psycopg.errors.CheckViolation):
        value(human, ack, run_id, uuid4(), "Unrelated receipt")
    reconciled = value(human, ack, *arguments)
    assert value(human, ack, *arguments) == reconciled
    assert reconciled["state"] == "blocked" and reconciled["reconciliation"]["call_id"] == original["id"]
    with pytest.raises(psycopg.errors.UniqueViolation):
        value(human, ack, run_id, original["id"], "Changed the record")
    value(human, APPROVE, new_id, Jsonb(plan), Jsonb(scopes))
    assert value(human, "SELECT rm.squad_run_decisions(10)") == []
    value(scheduler, BLOCK, new_id, "execute", "runtime_unavailable", None)
    assert value(scheduler, DUE) == []
    with pytest.raises(psycopg.errors.CheckViolation):
        value(human, RETRY, original["id"], uuid4(), CONTEXT, 1)
    assert value(scheduler, CLAIM, uuid4(), 60) is None


@pytest.mark.parametrize("return_original", [False, True], ids=["exhausted", "human-return"])
def test_rework_limit_and_independent_human_decision(project, return_original):
    from psycopg.types.json import Jsonb

    workspace, _, _, human, scheduler = project
    run_id, plan, scopes = authorization(human, workspace)
    value(human, APPROVE, run_id, Jsonb(plan), Jsonb(scopes))
    worker = uuid4()
    receipts = []
    previous = None
    for index, stage in enumerate(("execute", "review", "rework", "review-rework"), 1):
        task = value(scheduler, BEGIN, run_id, stage, worker, CONTEXT, previous)
        assert value(scheduler, SEND, run_id, stage, worker, None)
        verdict = None if index % 2 else "return"
        if index == 4 and return_original:
            first, digest = receipts[0]
            value(human, "SELECT rm.review_agent_work(%s,%s,%s,%s,%s)",
                  first, uuid4(), digest, "return", "The original result omitted a required check.")
            verdict = "accept"
        previous = str(index) * 64
        done = value(scheduler, FINISH_STEP, run_id, stage, worker, previous, None, verdict, None)
        receipts.append((task["id"], previous))
    assert done["state"] == "blocked"
    assert done["outcome"] == ("stale_predecessor" if return_original else "rework_exhausted")
    assert [(s["task_id"], s["result_sha256"]) for s in done["steps"]] == receipts
    assert value(scheduler, DUE) == []


def test_changed_database_binding_never_supplies_execution_authority(project):
    import psycopg
    from psycopg.types.json import Jsonb

    workspace, _, owner, human, scheduler = project
    run_id, plan, scopes = authorization(human, workspace)
    value(human, APPROVE, run_id, Jsonb(plan), Jsonb(scopes))
    assert value(scheduler, DUE)[0]["id"] == str(run_id)
    with owner.transaction(force_rollback=True):
        original_database = value(owner, "SELECT rm.current_database_id()")
        value(owner, "SELECT rm.reidentify_restored_database(%s,%s)", original_database, uuid4())
        assert value(owner, DUE) == []
        assert value(owner, WAKE) is None
        with pytest.raises(psycopg.errors.NoDataFound), owner.transaction():
            value(owner, BEGIN, run_id, "execute", uuid4(), CONTEXT, None)
