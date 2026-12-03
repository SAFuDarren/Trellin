# SPDX-License-Identifier: Apache-2.0
"""Check paged delivery history through a forward upgrade and Workbench reads."""

from contextvars import ContextVar
import os
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store
from research_multiplier.workbench.server import WorkbenchServer
from tests.postgres.test_agent_work import value
from tests.postgres.test_workbench_batch_reads import project, running_server
from tests.postgres.test_workbench_routes import _request


pytestmark = pytest.mark.postgres
_ROUTE = "/api/work-results"
_PAGE = "SELECT rm.read_work_result_linked_page(%s, %s, %s) AS result"
_DIGEST = "a" * 64
_STAMP = "2026-01-01 00:00:00+00"
_HISTORIES = 105


def _deliver(owner, workspace_id, actor, identifiers, *, finished=_STAMP):
    owner.execute("""
        INSERT INTO rm.agent_work_items (id, workspace_id, user_id, spec)
        SELECT task_id, %s, %s, jsonb_build_object(
            'title', 'Synthetic draft', 'mode', 'draft', 'agent_id', gen_random_uuid(),
            'agent_name', 'Fixture Agent', 'instructions', 'Unpublished fixture instructions'
        )
        FROM unnest(%s::uuid[]) AS selected(task_id)
    """, (workspace_id, actor, identifiers))
    owner.execute("""
        INSERT INTO rm.agent_work_attempts (task_id, generation, worker_id, started_at, expires_at,
                                           finished_at, state, result_sha256)
        SELECT task_id, 1, gen_random_uuid(), %s, %s, %s, 'delivered', %s
        FROM unnest(%s::uuid[]) AS selected(task_id)
    """, (finished, finished, finished, _DIGEST, identifiers))


def _history(owner, workspace_id, database_id, actor, offer_id, runs, tasks):
    owner.execute("""
        INSERT INTO rm.research_issue_offers (id, user_id, direction, inputs)
        VALUES (%s, %s, '{}', '[]')
    """, (offer_id, actor))
    _deliver(owner, workspace_id, actor, tasks)
    owner.execute("""
        INSERT INTO rm.squad_runs (id, database_id, workspace_id, user_id, offer_id, plan, scopes,
                                   state, stage, outcome, created_at)
        SELECT run_id, %s, %s, %s, %s, '{}', '{}', 'completed', 'report', 'passed', %s
        FROM unnest(%s::uuid[]) AS selected(run_id)
    """, (database_id, workspace_id, actor, offer_id, _STAMP, runs))
    owner.execute("""
        INSERT INTO rm.squad_run_steps (run_id, stage, task_id, worker_id, claimed_at, expires_at,
                                       submitted_at, result_sha256)
        SELECT run_id, 'execute', task_id, gen_random_uuid(), %s, %s, %s, %s
        FROM unnest(%s::uuid[], %s::uuid[]) AS selected(run_id, task_id)
    """, (_STAMP, _STAMP, _STAMP, _DIGEST, runs, tasks))


def test_workspace_history_pages_all_deliveries_with_forward_upgrade(tmp_path, monkeypatch):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from sqlalchemy.engine import make_url

    with project(tmp_path / "history", monkeypatch, revision="0087") as (workspace, logins):
        workspace_id = paths.workspace_id(workspace)
        database = conninfo_to_dict(logins["RM_HUMAN_DSN"])["dbname"]
        dsn = make_url(os.environ["RM_TEST_DSN"]).set(database=database).render_as_string(hide_password=False)
        offer_id = uuid4()
        run_ids = [uuid4() for _ in range(_HISTORIES)]
        task_ids = [UUID(int=index) for index in range(1, _HISTORIES + 1)]
        standalone, foreign = uuid4(), uuid4()
        with (
            psycopg.connect(dsn, autocommit=True) as owner,
            psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
        ):
            actor = value(human, "SELECT id FROM rm.current_local_user()")
            database_id = value(human, "SELECT rm.current_database_id()")
            _history(owner, workspace_id, database_id, actor, offer_id, run_ids, task_ids)
            _deliver(owner, workspace_id, actor, [standalone], finished="2025-12-31 00:00:00+00")
            _deliver(owner, uuid4(), actor, [foreign])
            assert len(value(human, "SELECT rm.list_squad_runs(%s)", offer_id)) == 100

            with running_server(workspace) as server:
                old_page = _request(server, "GET", _ROUTE + "?limit=50")
            assert [item["task_id"] for item in old_page["items"]] == list(map(str, task_ids[:50]))
            old_cursor = old_page["page"]["next_cursor"]
            before = value(owner, "SELECT jsonb_agg(to_jsonb(s) ORDER BY s.task_id) FROM rm.squad_run_steps s")

            upgrade(dsn)
            assert value(owner, "SELECT jsonb_agg(to_jsonb(s) ORDER BY s.task_id) FROM rm.squad_run_steps s") == before
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                value(human, _PAGE, None, None, 101)
            for role in ("AGENT", "SCHEDULER", "VERIFIER"):
                with psycopg.connect(logins[f"RM_{role}_DSN"], autocommit=True) as restricted:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        value(restricted, _PAGE, None, None, 50)

            queries = []
            in_read = ContextVar("results_history", default=False)
            original_query, original_read = Store.query, WorkbenchServer.read

            def read(server, action, *values):
                token = in_read.set(True)
                try:
                    return original_read(server, action, *values)
                finally:
                    in_read.reset(token)

            def counted(store, role, statement, *values):
                if in_read.get():
                    assert role == "human"
                    queries.append(statement)
                return original_query(store, role, statement, *values)

            monkeypatch.setattr(WorkbenchServer, "read", read)
            monkeypatch.setattr(Store, "query", counted)
            with running_server(workspace) as server:
                first = _request(server, "GET", _ROUTE + "?limit=50")
                second = _request(server, "GET", _ROUTE + "?limit=50&cursor=" + old_cursor)
                last = _request(server, "GET", _ROUTE + "?limit=50&cursor=" + second["page"]["next_cursor"])
                headers = {}
                maximum = _request(server, "GET", _ROUTE + "?limit=100", response_headers=headers)
                assert len(maximum["items"]) == 100
                assert int(headers["Content-Length"]) <= 128 * 1024
                _request(server, "GET", _ROUTE + "?limit=101", status=400)
            assert len(queries) == 8
            assert queries.count(_PAGE) == 4
            items = [item for page in (first, second, last) for item in page["items"]]
            assert [item["task_id"] for item in items] == list(map(str, [*task_ids, standalone]))
            assert all(page["counts"] == {"unplaced": _HISTORIES + 1, "supporting": 0}
                       for page in (first, second, last))
            assert {item["delivery_sha256"] for item in items} == {_DIGEST}
            assert [item["squad"]["run_id"] for item in items[:-1]] == list(map(str, run_ids))
            assert {item["squad"]["offer_id"] for item in items[:-1]} == {str(offer_id)}
            assert "squad" not in items[-1] and "instructions" not in items[-1]
            assert last["page"]["next_cursor"] is None
            with running_server(workspace) as reopened:
                assert _request(reopened, "GET", _ROUTE + "?limit=50") == first
                _request(reopened, "GET", _ROUTE + "/detail?task=" + str(foreign), status=404)
                newer = uuid4()
                _deliver(owner, workspace_id, actor, [newer], finished="2026-01-02 00:00:00+00")
                replay = _request(reopened, "GET", _ROUTE + "?limit=50&cursor=" + old_cursor)
                assert replay["items"] == second["items"]
                assert replay["counts"] == {"unplaced": _HISTORIES + 2, "supporting": 0}
                newest = _request(reopened, "GET", _ROUTE + "?limit=1")
                assert newest["items"][0]["task_id"] == str(newer)

            with project(tmp_path / "unrelated", monkeypatch) as (unrelated, _), running_server(unrelated) as other:
                assert _request(other, "GET", _ROUTE)["items"] == []
                _request(other, "GET", _ROUTE + "?cursor=" + old_cursor, status=400)
                _request(other, "GET", _ROUTE + "/detail?task=" + str(task_ids[0]), status=404)
