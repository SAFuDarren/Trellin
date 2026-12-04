"""Verify private task ownership across the forward migration on disposable PostgreSQL."""

from contextvars import ContextVar
import os
from uuid import UUID, uuid4

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import upgrade
from research_multiplier.storage.postgres import Store
from research_multiplier.workbench.server import WorkbenchServer
from tests.postgres.test_agent_work import value
from tests.postgres.test_squad_run_transitions import APPROVE, BEGIN, BLOCK, CONTEXT, authorization
from tests.postgres.test_workbench_batch_reads import project, running_server
from tests.postgres.test_workbench_results_history import _deliver, _history
from tests.postgres.test_workbench_routes import _request


pytestmark = pytest.mark.postgres
_LOOKUP = "SELECT rm.read_agent_work_squad_origins(%s::uuid[])"
_ROUTE = "/api/agent-work"


def test_work_origins_forward_upgrade_and_bounded_private_reads(tmp_path, monkeypatch):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict
    from psycopg.types.json import Jsonb
    from sqlalchemy.engine import make_url

    with project(tmp_path, monkeypatch, revision="0090") as (workspace, logins):
        workspace_id = paths.workspace_id(workspace)
        database = conninfo_to_dict(logins["RM_HUMAN_DSN"])["dbname"]
        dsn = make_url(os.environ["RM_TEST_DSN"]).set(database=database).render_as_string(hide_password=False)
        offer_id, manual, foreign = uuid4(), uuid4(), uuid4()
        runs = [uuid4() for _ in range(104)]
        tasks = [uuid4() for _ in runs]
        v1 = f"/api/v1/workspaces/{workspace_id}/agent-work"
        with psycopg.connect(dsn, autocommit=True) as owner, psycopg.connect(
            logins["RM_HUMAN_DSN"], autocommit=True,
        ) as human:
            actor = value(human, "SELECT id FROM rm.current_local_user()")
            physical = value(human, "SELECT rm.current_database_id()")
            _history(owner, workspace_id, physical, actor, offer_id, runs, tasks)
            # A blocked pre-migration step has no delivery but still owns its task.
            oldest, plan, scopes = authorization(human, workspace_id)
            value(human, APPROVE, oldest, Jsonb(plan), Jsonb(scopes))
            with psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler:
                worker = uuid4()
                task = value(scheduler, BEGIN, oldest, "execute", worker, CONTEXT, None)
                value(scheduler, BLOCK, oldest, "execute", "runtime_unavailable", worker)
            owner.execute("UPDATE rm.squad_runs SET created_at = TIMESTAMPTZ '2000-01-01' WHERE id = %s", (oldest,))
            runs.append(oldest)
            tasks.append(UUID(task["id"]))
            detail_path = _ROUTE + "?task=" + task["id"]
            public_detail_path = v1 + "/" + task["id"]
            _deliver(owner, workspace_id, actor, [manual])
            _deliver(owner, uuid4(), actor, [foreign])
            with running_server(workspace) as server:
                old = _request(server, "GET", _ROUTE)
                public = _request(server, "GET", v1)
                old_detail = _request(server, "GET", detail_path)
                assert old_detail == _request(server, "GET", public_detail_path)
                assert old_detail["task"]["status"] == "blocked" and old_detail["task"]["delivery"] is None
                assert old["tasks"] == public["items"]
                assert all("squad_run" not in task for task in old["tasks"])
            assert str(runs[-1]) not in {run["id"] for run in value(human, "SELECT rm.list_squad_runs(NULL)")}
            upgrade(dsn)
            expected = {str(task): {"run_id": str(run), "stage": "execute"}
                        for task, run in zip(tasks, runs, strict=True)}
            last = {str(tasks[-1]): expected[str(tasks[-1])]}
            assert value(human, _LOOKUP, [tasks[-1], manual, foreign, uuid4()]) == last
            assert value(human, _LOOKUP, []) == {}
            with pytest.raises(psycopg.errors.InvalidParameterValue):
                value(human, _LOOKUP, tasks)
            for role in ("AGENT", "SCHEDULER", "VERIFIER"):
                with psycopg.connect(logins[f"RM_{role}_DSN"], autocommit=True) as restricted:
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        value(restricted, _LOOKUP, [tasks[-1]])

            reads, batches = [], []
            recording = ContextVar("work_origin_read", default=False)
            query, read = Store.query, WorkbenchServer.read

            def record(server, action, *values):
                token = recording.set(True)
                try:
                    return read(server, action, *values)
                finally:
                    recording.reset(token)

            def count(store, role, statement, *values):
                if recording.get():
                    assert role == "human"
                    reads.append(statement)
                    if "rm.read_agent_work_squad_origins(" in statement and values:
                        batches.append(len(values[0]))
                return query(store, role, statement, *values)

            monkeypatch.setattr(WorkbenchServer, "read", record)
            monkeypatch.setattr(Store, "query", count)
            with running_server(workspace) as server:
                listed = _request(server, "GET", _ROUTE)["tasks"]
                assert len(reads) <= 5 and batches == [100, 6]
                assert {task["id"]: task["squad_run"] for task in listed if "squad_run" in task} == expected
                assert [{k: v for k, v in task.items() if k != "squad_run"} for task in listed] == old["tasks"]
                assert _request(server, "GET", v1) == public
                assert _request(server, "GET", public_detail_path) == old_detail
                assert batches == [100, 6]
                reads.clear()
                assert _request(server, "GET", detail_path)["task"] == {
                    **old_detail["task"], "squad_run": expected[task["id"]],
                }
                assert len(reads) <= 4 and batches == [100, 6, 1]

            # Both sides of a visible association must belong to the same authorized source.
            owner.execute("UPDATE rm.squad_runs SET database_id = %s WHERE id = %s", (uuid4(), runs[0]))
            assert value(human, "SELECT rm.read_agent_work(%s)", tasks[0]) is not None
            assert value(human, _LOOKUP, [tasks[0]]) == {}
            owner.execute("UPDATE rm.squad_run_steps SET task_id = %s WHERE run_id = %s", (foreign, runs[1]))
            assert value(human, "SELECT rm.read_squad_run(%s)", runs[1]) is not None
            assert value(human, _LOOKUP, [foreign]) == {}

            archived_as = uuid4()
            restored = value(owner, "SELECT rm.reidentify_verified_archive(%s,%s,%s)", physical, workspace_id, archived_as)
            assert value(human, _LOOKUP, [tasks[-1], tasks[0]]) == last
            current_task = uuid4()
            _deliver(owner, archived_as, actor, [current_task])
            owner.execute("UPDATE rm.squad_run_steps SET task_id = %s WHERE run_id = %s", (current_task, runs[1]))
            assert value(human, _LOOKUP, [current_task]) == {}
            value(owner, "SELECT rm.reidentify_restored_database(%s,%s)", restored, uuid4())
            assert value(human, _LOOKUP, [tasks[-1], current_task]) == {}
