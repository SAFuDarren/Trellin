# SPDX-License-Identifier: Apache-2.0
"""Test persisted Work authorizations with ordinary project PostgreSQL roles."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import UUID, uuid4

import pytest

from research_multiplier.protocol.serialization import fingerprint
from research_multiplier.storage.migrate import upgrade
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_agent_work import bind, value
from tests.postgres.test_squad_run_transitions import APPROVE, BEGIN, BLOCK, CONTEXT, DUE, READ_RUN, authorization


pytestmark = pytest.mark.postgres
AUTHORIZE = "SELECT rm.authorize_work_auto_claim(%s,%s,%s)"
LIST = "SELECT rm.list_work_auto_claims(%s,%s)"
READ = "SELECT rm.read_work_auto_claim(%s)"
CLAIM = "SELECT rm.claim_work_auto_claim(%s,%s)"
REVOKE = "SELECT rm.revoke_work_auto_claim(%s)"


@pytest.fixture
def project():
    import psycopg
    from psycopg.types.json import Jsonb

    with disposable_database() as dsn:
        upgrade(dsn, "0091")
        with (
            project_logins(dsn) as logins,
            psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
            psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler,
            psycopg.connect(dsn, autocommit=True) as owner,
        ):
            workspace, database = bind(human)
            old_id, plan, scopes = authorization(human, workspace)
            value(human, APPROVE, old_id, Jsonb(plan), Jsonb(scopes))
            old = value(scheduler, BLOCK, old_id, "execute", "fixture_finished", None)
            upgrade(dsn)
            assert old == value(human, READ_RUN, old_id)
            assert value(human, LIST, None, None) == []
            yield workspace, database, logins, human, scheduler, owner, old


def policy(human, workspace, *, candidates=1):
    recorded = [authorization(human, workspace) for _ in range(candidates)]
    identifier, first, _ = recorded[0]
    offer = first["offer"]["id"]
    choices = []
    for _, plan, scopes in recorded:
        plan["offer"]["id"] = offer
        plan["id"] = fingerprint({key: field for key, field in plan.items() if key != "id"})
        for role, scope in scopes.items():
            scope["request_sha256"] = fingerprint({"run_id": str(identifier), "plan_id": plan["id"], "role": role})
        choices.append({"plan": plan, "scopes": scopes, "match_reasons": []})
    terms = {"candidates": choices, "offer_fingerprint": fingerprint(first["offer"]),
             "request_sha256": fingerprint(["work auto-claim fixture", str(identifier)]), "required_tools": []}
    return identifier, UUID(offer), terms


def executor(candidate):
    return UUID(candidate["plan"]["roles"]["executor"]["agent_id"])


def test_claim_commits_exactly_one_owner_and_run(project):
    import psycopg
    from psycopg.types.json import Jsonb

    workspace, _, logins, human, scheduler, _, _ = project
    identifier, offer, terms = policy(human, workspace, candidates=2)
    pending = value(human, AUTHORIZE, identifier, offer, Jsonb(terms))
    assert pending["state"] == "pending" and pending["run_id"] is None
    assert value(human, AUTHORIZE, identifier, offer, Jsonb(terms)) == pending
    with pytest.raises(psycopg.errors.UniqueViolation):
        value(human, AUTHORIZE, identifier, offer, Jsonb({**terms, "request_sha256": "1" * 64}))
    assert value(scheduler, DUE) == []
    assert value(human, CLAIM, identifier, uuid4()) is None

    with human.transaction(force_rollback=True):
        assert value(human, CLAIM, identifier, executor(terms["candidates"][0]))["run_id"] == str(identifier)
        assert value(human, READ_RUN, identifier)["state"] == "ready"
    assert value(human, READ, identifier) == pending
    assert value(scheduler, DUE) == []

    contenders = [executor(choice) for choice in terms["candidates"]]
    ready = Barrier(len(contenders), timeout=10)

    def concurrently_claim(agent_id):
        with psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as connection:
            ready.wait()
            return value(connection, CLAIM, identifier, agent_id)

    with ThreadPoolExecutor(max_workers=len(contenders)) as pool:
        results = list(pool.map(concurrently_claim, contenders))
    [winner] = [row for row in results if row is not None]
    winning_agent = UUID(winner["executor_id"])
    chosen = next(choice for choice in terms["candidates"] if executor(choice) == winning_agent)
    assert winner["state"] == "claimed" and winner["run_id"] == str(identifier)
    [approved] = value(scheduler, DUE)
    assert approved["id"] == str(identifier)
    assert approved["plan"] == chosen["plan"] and approved["scopes"] == chosen["scopes"]
    assert value(scheduler, BEGIN, identifier, "execute", uuid4(), CONTEXT, None)["spec"]["agent_id"] == str(winning_agent)

    with psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as reopened:
        assert value(reopened, CLAIM, identifier, winning_agent) == winner
        assert value(reopened, REVOKE, identifier) == winner
        assert value(reopened, LIST, offer, None) == [winner]
        assert value(reopened, LIST, None, None) == []


@pytest.mark.parametrize("finish_before_poll", [False, True])
def test_manual_run_supersedes_pending_authorization(project, finish_before_poll):
    from psycopg.types.json import Jsonb

    workspace, _, _, human, scheduler, _, _ = project
    ticket, offer, terms = policy(human, workspace)
    [choice] = terms["candidates"]
    value(human, AUTHORIZE, ticket, offer, Jsonb(terms))
    manual = uuid4()
    value(human, APPROVE, manual, Jsonb(choice["plan"]), Jsonb(choice["scopes"]))
    if finish_before_poll:
        value(scheduler, BLOCK, manual, "execute", "fixture_finished", None)
    assert value(human, CLAIM, ticket, executor(choice)) is None
    [superseded] = value(human, LIST, offer, None)
    assert (superseded["state"], superseded["reason"], superseded["run_id"]) == ("revoked", "manual_run_present", None)
    assert value(human, READ_RUN, ticket) is None
    assert value(human, LIST, None, None) == []


def test_manual_run_on_another_offer_can_reuse_the_ticket_without_dispatching_it(project):
    from psycopg.types.json import Jsonb

    workspace, _, _, human, _, _, _ = project
    ticket, offer, terms = policy(human, workspace)
    [choice] = terms["candidates"]
    value(human, AUTHORIZE, ticket, offer, Jsonb(terms))
    _, plan, scopes = authorization(human, workspace)
    manual = value(human, APPROVE, ticket, Jsonb(plan), Jsonb(scopes))

    assert value(human, CLAIM, ticket, executor(choice)) is None
    [superseded] = value(human, LIST, offer, None)
    assert (superseded["state"], superseded["reason"], superseded["run_id"]) == ("revoked", "manual_run_present", None)
    assert value(human, READ_RUN, ticket) == manual


def test_auto_claim_permissions_validation_and_restored_binding(project):
    import psycopg
    from psycopg.types.json import Jsonb

    workspace, database, logins, human, scheduler, owner, old = project
    ticket, offer, terms = policy(human, workspace)
    [choice] = terms["candidates"]
    for role in ("executor", "reviewer"):
        for external in (True, None):
            invalid = deepcopy(terms)
            scope = invalid["candidates"][0]["scopes"][role]
            if external is None:
                scope.pop("external")
            else:
                scope["external"] = external
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                value(human, AUTHORIZE, ticket, offer, Jsonb(invalid))
    foreign = deepcopy(terms)
    foreign["candidates"][0]["plan"]["workspace_id"] = str(uuid4())
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        value(human, AUTHORIZE, ticket, offer, Jsonb(foreign))
    with pytest.raises(psycopg.errors.InvalidParameterValue):
        value(human, AUTHORIZE, ticket, offer, Jsonb({**terms, "candidates": [choice, choice]}))

    granted = value(human, AUTHORIZE, ticket, offer, Jsonb(terms))
    for capability in ("AGENT", "SCHEDULER", "VERIFIER"):
        with psycopg.connect(logins[f"RM_{capability}_DSN"], autocommit=True) as reader:
            for statement, args in (
                (AUTHORIZE, (ticket, offer, Jsonb(terms))), (LIST, (None, None)), (READ, (ticket,)),
                (CLAIM, (ticket, executor(choice))), (REVOKE, (ticket,)),
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    value(reader, statement, *args)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        value(human, "SELECT count(*) FROM rm.work_auto_claims")

    value(owner, "SELECT rm.reidentify_verified_archive(%s,%s,%s)", database, workspace, uuid4())
    assert value(human, READ, ticket) is None
    assert value(human, LIST, offer, None) == []
    assert value(human, CLAIM, ticket, executor(choice)) is None
    assert value(human, REVOKE, ticket) is None
    assert value(scheduler, DUE) == []
    assert value(human, READ_RUN, UUID(old["id"]))["archived_workspace_id"] == str(workspace)
    assert value(owner, "SELECT count(*) FROM rm.work_auto_claims WHERE id = %s", ticket) == 1
    assert value(owner, "SELECT state FROM rm.work_auto_claims WHERE id = %s", ticket) == granted["state"]


def test_revocation_and_pending_pages(project):
    from psycopg.types.json import Jsonb

    workspace, _, _, human, _, _, _ = project
    tickets = []
    for _ in range(21):
        ticket, offer, terms = policy(human, workspace)
        tickets.append((ticket, value(human, AUTHORIZE, ticket, offer, Jsonb(terms))))
    tickets.sort(key=lambda row: row[0])
    first = value(human, LIST, None, None)
    assert first == [row for _, row in tickets[:20]]
    assert value(human, LIST, None, tickets[19][0]) == [tickets[20][1]]
    last_id, last = tickets[-1]
    cursor = value(human, "SELECT rm.workspace_event_cursor(%s)", workspace)
    revoked = value(human, REVOKE, last_id)
    assert revoked["state"] == "revoked" and revoked["run_id"] is None
    assert value(human, REVOKE, last_id) == revoked
    assert value(human, AUTHORIZE, last_id, UUID(last["offer_id"]), Jsonb(last["terms"])) == revoked
    assert value(human, CLAIM, last_id, executor(last["terms"]["candidates"][0])) is None
    assert value(human, LIST, None, tickets[19][0]) == []
    assert value(human, """
        SELECT count(*) FROM rm.read_workspace_events(%s,%s,20)
        WHERE type = 'workspace.changed' AND data = '{"area":"activity"}'::jsonb
    """, workspace, cursor) == 1
