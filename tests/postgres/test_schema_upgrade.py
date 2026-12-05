# SPDX-License-Identifier: Apache-2.0

from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from io import StringIO
import json
from pathlib import Path
import shutil
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

import pytest

from research_multiplier.storage import credentials, migrate, paths, project_archive
from research_multiplier.storage.artifacts import Artifacts
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store
from research_multiplier.workbench import desktop
from research_multiplier.workflows import proof_graph, workbench_agent_work, workbench_research_issues
from research_multiplier.workflows.agent_work_handoffs import publish_delivery
from research_multiplier.workflows.agent_work_runner import build_delivery
from tests._native_db import disposable_database, project_logins
from tests.postgres.test_agent_work import CLAIM, FINISH, REVIEW, SUBMIT, spec, value
from tests.postgres.test_claim_withdrawal import frozen_claim


pytestmark = pytest.mark.postgres


def assert_current_schema(connection):
    revision, = connection.execute("SELECT version_num FROM public.rm_alembic_version").fetchone()
    assert revision == migration_head()
    assert connection.execute("SELECT extname FROM pg_extension WHERE extname = 'vector'").fetchone() == ("vector",)


def test_empty_database_upgrades_to_current_schema():
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn)
        with psycopg.connect(dsn) as connection:
            assert_current_schema(connection)
            assert connection.execute("SELECT rm.current_database_id()").fetchone()[0] is not None


def test_upgrade_from_0068_preserves_database_identity():
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0068")
        with psycopg.connect(dsn) as connection:
            assert connection.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == ("0068",)
            original_identity, = connection.execute("SELECT rm.current_database_id()").fetchone()

        upgrade(dsn)
        with psycopg.connect(dsn) as connection:
            assert_current_schema(connection)
            assert original_identity is not None
            assert connection.execute("SELECT rm.current_database_id()").fetchone() == (original_identity,)


@pytest.mark.parametrize("revision", ["0070", "0080", "0081", "0084"])
def test_native_upgrade_archives_bound_project_and_reopens_same_database(tmp_path, monkeypatch, revision):
    import psycopg

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for key in credentials.KEYS:
        monkeypatch.setenv(key, "")
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    workspace_id = paths.workspace_id(workspace)
    original = workspace / "inputs" / "original.txt"
    original.write_bytes(b"Disposable project archive fixture.\n")

    with disposable_database() as dsn, disposable_database() as other_dsn:
        upgrade(dsn, revision)
        upgrade(other_dsn, "0080")
        with psycopg.connect(dsn, autocommit=True) as connection:
            database_id, = connection.execute("SELECT rm.current_database_id()").fetchone()
            connection.execute("SELECT rm.bind_research_workspace(%s, %s)", (workspace_id, database_id))
        paths.bind_database(workspace, database_id)

        with project_logins(dsn) as logins:
            credentials.write(workspace_id, {**logins, "RM_MIGRATION_DSN": other_dsn})
            refused = StringIO()
            assert desktop._upgrade_project(str(workspace), refused) == 2
            assert json.loads(refused.getvalue()) == {"version": 1, "status": "error", "code": "unbound"}
            assert list((workspace / "backups").iterdir()) == []

            credentials.write(workspace_id, {**logins, "RM_MIGRATION_DSN": dsn})
            output = StringIO()
            assert desktop._upgrade_project(str(workspace), output) == 0
            reply = json.loads(output.getvalue())
            assert (reply["version"], reply["status"]) == (1, "ready")
            archive = Path(reply["backup"])
            assert archive.parent == workspace / "backups"
            archived = project_archive.verify(archive)
            assert archived["schema_revision"] == revision
            assert archived["database_id"] == str(database_id)
            assert (archive / "project" / "inputs" / original.name).read_bytes() == original.read_bytes()

            repeated = StringIO()
            assert desktop._upgrade_project(str(workspace), repeated) == 0
            assert json.loads(repeated.getvalue()) == {"version": 1, "status": "ready", "backup": None}
            assert list((workspace / "backups").iterdir()) == [archive]

        with psycopg.connect(dsn) as connection:
            assert_current_schema(connection)
            assert connection.execute("SELECT * FROM rm.current_workspace_binding()").fetchone() == (
                database_id, workspace_id,
            )
            assert connection.execute("""
                SELECT to_regprocedure('rm.workbench_codex_release_available(uuid)') IS NOT NULL
                       AND to_regprocedure('rm.read_workbench_proof_draft(uuid,uuid,text)') IS NOT NULL
                       AND to_regprocedure('rm.offer_research_issue(uuid,uuid,jsonb,jsonb)') IS NOT NULL
            """).fetchone() == (True,)


def _fixture_migration_head(tmp_path, monkeypatch):
    from alembic.config import Config

    previous_head = migration_head()
    with migrate._migration_config() as package:
        script_dir = tmp_path / "fixture-migrations"
        shutil.copytree(package.get_main_option("script_location"), script_dir,
                        ignore=shutil.ignore_patterns("__pycache__"))
    next_head = "after_0085_fixture"
    fault = tmp_path / "interrupt-upgrade"
    (script_dir / "versions" / f"{next_head}.py").write_text(
        f"""from pathlib import Path
from alembic import op

revision = {next_head!r}
down_revision = {previous_head!r}

def upgrade():
    op.execute("CREATE TABLE rm.desktop_upgrade_fixture (value text NOT NULL)")
    if Path({str(fault)!r}).exists():
        raise RuntimeError("Synthetic migration interrupted after DDL")
""", encoding="utf-8",
    )

    @contextmanager
    def fixture_config():
        config = Config()
        config.set_main_option("script_location", str(script_dir).replace("%", "%%"))
        yield config

    monkeypatch.setattr(migrate, "_migration_config", fixture_config)
    return next_head, fault, script_dir


def _seed_workbench_upgrade_fixture(workspace, logins):
    import psycopg

    with paths.use_workspace(workspace, strict=True), Store() as store:
        claim = frozen_claim(store, "Upgrade fixture", "True ∧ True")
        work, task, worker = uuid4(), uuid4(), uuid4()
        request = {"offer_id": str(work), "direction": {
            "title": "Continue the fixture", "question": "Which versions are preserved?",
            "deliverable": "A verified comparison", "acceptance_criteria": "Retain the original review",
            "required_capabilities": ["file.read"], "claim_id": claim,
        }}
        offer = store.transaction("human", lambda: workbench_research_issues.offer(store, request, lambda _: None))
        artifacts = Artifacts(paths.object_store())
        context = artifacts.put({"inputs": [], "instructions": "Compare the recorded versions."})
        output = build_delivery("draft", {}, {
            "summary": "Preserve the approved receipt", "body": "The recorded versions match.",
        })
        attempt = {"workspace_id": str(paths.workspace_id(workspace)), "task_id": str(task),
                   "generation": 1, "context": context}
        receipt = publish_delivery(artifacts, attempt, artifacts.put(output))

    with (
        psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
        psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler,
    ):
        value(human, SUBMIT, task, spec("draft", context_sha256=context["sha256"],
                                      instructions="Compare the recorded versions.", criteria="Retain the review."))
        assert value(scheduler, CLAIM, worker, 30)["id"] == str(task)
        value(scheduler, FINISH, task, 1, worker, receipt["sha256"], None)
        review = value(human, REVIEW, task, uuid4(), receipt["sha256"], "accept", "The fixtures match.")["review"]
    return claim, offer, task, receipt, output, review


_UPGRADE_LAUNCHER = """
from contextlib import contextmanager
import sys
from alembic.config import Config
from research_multiplier.storage import migrate
from research_multiplier.workbench import desktop

@contextmanager
def config():
    fixture = Config()
    fixture.set_main_option("script_location", sys.argv[2].replace("%", "%%"))
    yield fixture

migrate._migration_config = config
raise SystemExit(desktop._upgrade_project(sys.argv[1], sys.stdout))
"""
_MIGRATION_LOCK = "hashtext('research-multiplier-migration')"


def _competing_upgrades(dsn, workspace, scripts):
    import psycopg

    command = [sys.executable, "-B", "-c", _UPGRADE_LAUNCHER, str(workspace), str(scripts)]
    with (
        ThreadPoolExecutor(max_workers=2) as pool,
        psycopg.connect(dsn, autocommit=True) as connection,
    ):
        connection.execute(f"SELECT pg_advisory_lock({_MIGRATION_LOCK})")
        try:
            calls = [pool.submit(subprocess.run, command, capture_output=True, text=True, timeout=60) for _ in range(2)]
            deadline = monotonic() + 20
            while monotonic() < deadline:
                waiting, = connection.execute("""
                    SELECT count(*) FROM pg_locks
                    WHERE locktype = 'advisory' AND NOT granted
                      AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
                """).fetchone()
                if waiting == 2:
                    break
                if any(call.done() for call in calls):
                    pytest.fail("A launcher exited before both reached the shared migration lock.")
                sleep(0.05)
            else:
                pytest.fail("Both launchers must queue on the migration lock before the backup.")
            assert list((workspace / "backups").iterdir()) == []
        finally:
            connection.execute(f"SELECT pg_advisory_unlock({_MIGRATION_LOCK})")
        replies = []
        for call in calls:
            completed = call.result()
            assert completed.returncode == 0
            replies.append(json.loads(completed.stdout))
    current, upgraded = sorted(replies, key=lambda reply: reply["backup"] is not None)
    assert current == {"version": 1, "status": "ready", "backup": None}
    return upgraded


@pytest.mark.parametrize("interrupt", [False, True])
def test_native_upgrade_from_0085_preserves_work_and_receipt(tmp_path, monkeypatch, interrupt):
    import psycopg

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for key in credentials.KEYS:
        monkeypatch.setenv(key, "")
    workspace = paths.initialize_workspace(tmp_path / "workspace")
    workspace_id = paths.workspace_id(workspace)
    original = workspace / "inputs" / "original.txt"
    original_text = b"Disposable upgrade fixture.\n"
    original.write_bytes(original_text)
    next_head, fault, scripts = _fixture_migration_head(tmp_path, monkeypatch)

    with disposable_database() as dsn:
        upgrade(dsn, "0085")
        with psycopg.connect(dsn, autocommit=True) as owner:
            database_id, = owner.execute("SELECT rm.current_database_id()").fetchone()
            owner.execute("SELECT rm.bind_research_workspace(%s, %s)", (workspace_id, database_id))
        paths.bind_database(workspace, database_id)

        with project_logins(dsn) as logins:
            credentials.write(workspace_id, {**logins, "RM_MIGRATION_DSN": dsn})
            for key, setting in logins.items():
                monkeypatch.setenv(key, setting)
            claim, offer, task, receipt, output, review = _seed_workbench_upgrade_fixture(workspace, logins)

            if interrupt:
                fault.touch()
                failed = StringIO()
                assert desktop._upgrade_project(str(workspace), failed) == 2
                assert json.loads(failed.getvalue()) == {"version": 1, "status": "error", "code": "upgrade-failed"}
                fault.unlink()
                with psycopg.connect(dsn) as owner:
                    assert owner.execute("""
                        SELECT version_num, to_regclass('rm.desktop_upgrade_fixture')
                        FROM public.rm_alembic_version
                    """).fetchone() == ("0085", None)
                previous, = list((workspace / "backups").iterdir())
                assert project_archive.verify(previous)["schema_revision"] == "0085"

            if interrupt:
                result = StringIO()
                assert desktop._upgrade_project(str(workspace), result) == 0
                reply = json.loads(result.getvalue())
            else:
                reply = _competing_upgrades(dsn, workspace, scripts)
            assert (reply["version"], reply["status"]) == (1, "ready")
            archive = Path(reply["backup"])
            archived = project_archive.verify(archive)
            assert archived["schema_revision"] == "0085"
            assert archived["database_id"] == str(database_id)
            assert paths.workspace_id(archive / "project") == workspace_id
            archived_artifacts = Artifacts(archive / "project" / "objects", workspace=False)
            assert archived_artifacts.read_json(receipt)["attempt"]["workspace_id"] == str(workspace_id)
            assert original.read_bytes() == original_text

            backups = set((workspace / "backups").iterdir())
            assert len(backups) == (2 if interrupt else 1)
            repeated = StringIO()
            assert desktop._upgrade_project(str(workspace), repeated) == 0
            assert json.loads(repeated.getvalue()) == {"version": 1, "status": "ready", "backup": None}
            assert set((workspace / "backups").iterdir()) == backups

            with ExitStack() as resources:
                reopened = desktop._open(str(workspace), resources, expected_project=workspace_id)
                claims = reopened.read(proof_graph.claims)
                assert claim in {str(row["id"]) for row in claims}
                offers = reopened.read(workbench_research_issues.list_offers, None)
                assert [row["id"] for row in offers["issues"]] == [offer["issue"]["id"]]
                checked = reopened.read(workbench_agent_work.task_detail, task)["task"]
                assert (checked["delivery_sha256"], checked["delivery"], checked["review"]) == (
                    receipt["sha256"], output, review,
                )

        with psycopg.connect(dsn) as owner:
            assert owner.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (next_head,)
            assert owner.execute("SELECT * FROM rm.current_workspace_binding()").fetchone() == (
                database_id, workspace_id,
            )
