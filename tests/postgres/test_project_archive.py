# SPDX-License-Identifier: Apache-2.0

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.parse import parse_qsl, quote, urlencode
from uuid import UUID, uuid4

import pytest

from research_multiplier.cli import main
from research_multiplier.storage import paths, project_archive
from research_multiplier.storage.migrate import upgrade
from tests._native_db import disposable_database, project_logins


pytestmark = pytest.mark.postgres


def _restore_uri(dsn, socket_alias):
    from psycopg.conninfo import conninfo_to_dict

    host = conninfo_to_dict(dsn).get("host", "")
    if not host.startswith("/"):
        return dsn

    socket_alias.symlink_to(host, target_is_directory=True)
    base, _, query = dsn.partition("?")
    options = dict(parse_qsl(query, keep_blank_values=True))
    options["host"] = str(socket_alias)
    return f"{base}?{urlencode(options, quote_via=quote)}"


def test_restore_rejects_keyword_dsn_before_import_and_retries_with_uri(tmp_path, monkeypatch, capsys):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    source = paths.initialize_workspace(tmp_path / "source")
    note = source / "inputs" / "note.txt"
    note.write_text("Project archive regression fixture.\n", encoding="utf-8")
    archive = tmp_path / "archive"
    restored = tmp_path / "new" / "workspace"

    with disposable_database() as source_dsn, disposable_database() as target_dsn:
        upgrade(source_dsn)
        with psycopg.connect(source_dsn, autocommit=True) as connection:
            database_id, = connection.execute("SELECT rm.current_database_id()").fetchone()
            connection.execute("SELECT rm.bind_research_workspace(%s, %s)", (paths.workspace_id(source), database_id))
            original_user, = connection.execute("SELECT id FROM rm.current_local_user()").fetchone()
        paths.bind_database(source, database_id)
        monkeypatch.setenv("RM_MIGRATION_DSN", source_dsn)
        assert main(["--workspace", str(source), "research", "backup-project", "--out", str(archive)]) == 0
        capsys.readouterr()
        assert main(["--workspace", str(source), "research", "latest-backup", "--directory", str(tmp_path)]) == 0
        assert f'"directory": "{archive}"' in capsys.readouterr().out

        with TemporaryDirectory(prefix="rmr-") as directory:
            uri = _restore_uri(target_dsn, Path(directory) / "with space")
            command = ["research", "restore-project", str(archive), str(restored)]
            # Converting the URI to keyword form must retain the same target.
            monkeypatch.setenv("RM_MIGRATION_DSN", make_conninfo(**conninfo_to_dict(uri)))
            assert main(command) == 2
            assert capsys.readouterr().err == (
                "Error: Use a postgresql:// URL in RM_MIGRATION_DSN to restore a project.\n"
            )
            assert not restored.parent.exists()
            with psycopg.connect(uri) as connection:
                assert connection.execute("SELECT to_regnamespace('rm') IS NULL").fetchone() == (True,)
                assert connection.execute("""
                    SELECT count(*) FROM pg_catalog.pg_tables
                    WHERE schemaname !~ '^pg_' AND schemaname <> 'information_schema'
                """).fetchone() == (0,)

            monkeypatch.setenv("RM_MIGRATION_DSN", uri)
            assert main(command) == 0

        assert (restored / "inputs" / note.name).read_bytes() == note.read_bytes()
        assert paths.workspace_id(restored) != paths.workspace_id(source)
        assert paths.local_user_id(restored) == original_user
        with psycopg.connect(target_dsn) as connection:
            identity, workspace = connection.execute(
                "SELECT database_id, workspace_id FROM rm.current_workspace_binding()"
            ).fetchone()
        assert identity == paths.database_id(restored) != database_id
        assert workspace == paths.workspace_id(restored)


def test_restored_history_is_read_only_and_receipts_keep_the_archived_identity(tmp_path, monkeypatch):
    """Use the real 0085 schema, pg_dump/pg_restore and the same reads as the Workbench."""
    import psycopg

    from research_multiplier.storage.artifacts import Artifacts
    from research_multiplier.storage.postgres import Store, bind_workspace
    from research_multiplier.workflows import workbench_agent_work as work, workbench_research_issues as issues
    from tests.postgres.test_agent_work import CLAIM, FINISH, LIST, READ, RETRY, REVIEW, SUBMIT, spec, value
    from tests.postgres.test_research_issues import DIRECTION
    from tests.postgres.test_schema_upgrade import _seed_workbench_upgrade_fixture

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    source = paths.initialize_workspace(tmp_path / "source")
    restored = tmp_path / "restored"
    origin = paths.workspace_id(source)
    archive = tmp_path / "archive"
    external = tmp_path / "external.txt"
    external.write_bytes(b"An independently maintained source.\n")
    digest = hashlib.sha256(external.read_bytes()).hexdigest()
    reference, pinned_offer = uuid4(), uuid4()
    pin_request = {"offer_id": str(pinned_offer), "direction": DIRECTION,
                   "inputs": [{"reference_id": str(reference), "sha256": digest}]}
    observed = {"source_id": str(origin), "revision": str(uuid4()), "status": "available",
                "files": [{"reference_id": str(reference), "status": "unchanged", "sha256": digest}]}
    interrupted, queued, foreign = uuid4(), uuid4(), uuid4()
    worker = uuid4()
    connection_id, assignee = str(uuid4()), str(uuid4())
    current_agents = []
    connection = {"id": connection_id, "provider": "codex-cli", "model": "fixture", "fingerprint": "a" * 64}
    config = SimpleNamespace(provider="codex-cli", private=True, timeout_seconds=30, max_output_tokens=100)
    dispatcher = work.AgentWork(SimpleNamespace(resolve=lambda _: (config, connection)),
                                SimpleNamespace(list=lambda: current_agents))
    fresh = {"task_id": str(uuid4()), "mode": "draft", "agent_id": assignee, "title": "Recheck the fixture",
             "instructions": "Compare the selected revision.", "criteria": "Record the comparison."}
    profile = {"id": assignee, "name": "Reviewer", "revision": 1, "connection_id": connection_id,
               "instructions": "Review the selected fixture."}
    with disposable_database() as prior, disposable_database() as destination:
        upgrade(prior, "0085")
        with project_logins(prior) as logins, paths.use_workspace(source, strict=True):
            for key, setting in logins.items():
                monkeypatch.setenv(key, setting)
            bind_workspace(source)
            _, offer, finished, receipt, output, review = _seed_workbench_upgrade_fixture(source, logins)
            receipt_bytes = Artifacts(paths.object_store()).read(receipt)
            with Store() as store:
                pinned = store.transaction("human", lambda: issues.offer(store, pin_request, lambda _: observed))
                pins = pinned["issue"]["inputs"]
            with (psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
                  psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler,
                  psycopg.connect(prior, autocommit=True) as owner):
                value(human, SUBMIT, interrupted, spec())
                value(scheduler, CLAIM, worker, 30)
                owner.execute("""UPDATE rm.agent_work_attempts SET started_at = now() - interval '2 minutes',
                                     expires_at = now() - interval '1 minute' WHERE task_id = %s""", (interrupted,))
                assert value(scheduler, CLAIM, worker, 30) is None
                assert value(human, READ, interrupted)["state"] == "interrupted"
                queued_spec = spec()
                value(human, SUBMIT, queued, queued_spec)
                value(human, SUBMIT, foreign, spec())
                # An unrelated row is deliberately NOT part of the verified binding.
                owner.execute("UPDATE rm.agent_work_items SET workspace_id = %s WHERE id = %s", (uuid4(), foreign))
                assert value(human, READ, foreign) is None
                expected = {item["id"]: item for item in value(human, LIST)}
            monkeypatch.setenv("RM_MIGRATION_DSN", prior)
            project_archive.backup(archive)
            assert project_archive.verify(archive)["schema_revision"] == "0085"
            with Store() as store:
                current_agents.append(profile)
                original_approval = dispatcher.preview(store, fresh)
                current_agents.clear()
                original = work.task_detail(store, finished)["task"]
            assert original["delivery"] == output and original["review"] == review
            monkeypatch.setenv("RM_MIGRATION_DSN", destination)
            project_archive.restore(archive, restored)
            assert paths.workspace_id(restored) != origin
            assert paths.database_id(restored) != paths.database_id(source)
            with Store() as store:
                assert work.task_detail(store, finished)["task"] == original
        with project_logins(destination) as logins, paths.use_workspace(restored, strict=True):
            for key, setting in logins.items():
                monkeypatch.setenv(key, setting)
            for _ in range(2):
                with Store() as store:
                    listed = work.list_tasks(store)["tasks"]
                    assert {item["id"] for item in listed} == set(expected)
                    assert all(item["archived_workspace_id"] == str(origin) for item in listed)
                    assert work.task_detail(store, finished)["task"] == {
                        **original, "archived_workspace_id": str(origin),
                    }
                    archived_offer = issues.read_offer_status(store, UUID(offer["issue"]["id"]), lambda: None)
                    assert archived_offer["direction"] == offer["issue"]["direction"]
                    archived_pin = issues.read_offer_status(store, pinned_offer, lambda: observed)
                    assert archived_pin["inputs"] == pins
                    assert archived_pin["input_status"] == "source_unavailable"
                    with pytest.raises(issues.ResearchIssuePreviewError, match="research_issue.input_unavailable"):
                        issues.read_offer(store, pinned_offer, lambda: None)
                    assert Artifacts(paths.object_store()).read(receipt) == receipt_bytes
            with (psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
                  psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler,
                  psycopg.connect(logins["RM_AGENT_DSN"], autocommit=True) as agent):
                assert value(human, READ, foreign) is None
                assert value(scheduler, CLAIM, worker, 30) is None
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    value(agent, READ, finished)
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    human.execute("SELECT * FROM rm.restored_workspace_history")
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    value(human, "SELECT rm.reidentify_verified_archive(%s,%s,%s)",
                          paths.database_id(restored), paths.workspace_id(restored), uuid4())
                with pytest.raises(psycopg.errors.NoDataFound):
                    value(human, SUBMIT, queued, queued_spec)
                with pytest.raises(psycopg.errors.NoDataFound):
                    value(human, RETRY, interrupted, uuid4(), queued_spec.obj["context_sha256"], 1)
                with pytest.raises(psycopg.errors.NoDataFound):
                    value(human, REVIEW, finished, uuid4(), receipt["sha256"], "return", "No inherited review")
                with pytest.raises(psycopg.errors.CheckViolation):
                    value(human, SUBMIT, uuid4(), spec("review", predecessor_id=str(finished),
                                                      predecessor_sha256=receipt["sha256"]))
                with pytest.raises(psycopg.errors.NoDataFound):
                    value(scheduler, FINISH, interrupted, 1, worker, receipt["sha256"], None)
                for identifier, item in expected.items():
                    assert value(human, READ, identifier) == {**item, "archived_workspace_id": str(origin)}
                with Store() as store:
                    with pytest.raises(work.AgentWorkError, match="agentWork.agentUnavailable"):
                        dispatcher.preview(store, fresh)
                    current_agents.append(profile)
                    with monkeypatch.context() as offline:
                        offline.delenv("RM_SCHEDULER_DSN")
                        with pytest.raises(work.AgentWorkError, match="agentWork.runtimeUnavailable"):
                            dispatcher.preview(store, fresh)
                    consent = {**fresh, "token": original_approval["token"], "confirm_external": False}
                    with pytest.raises(work.AgentWorkError, match="agentWork.stale"):
                        dispatcher.start(store, consent)
                    with pytest.raises(work.AgentWorkError, match="agentWork.stale"):
                        dispatcher.preview_retry(store, {"task_id": str(interrupted), "action_id": str(uuid4())})
                    with pytest.raises(work.AgentWorkError, match="agentWork.stale"):
                        dispatcher.preview(store, {**fresh, "mode": "review", "predecessor_id": str(finished)})
                    renewed = dispatcher.preview(store, fresh)
                    dispatcher.start(store, {**fresh, "token": renewed["token"], "confirm_external": False})
                assert value(scheduler, CLAIM, worker, 30)["id"] == fresh["task_id"]
                assert value(scheduler, CLAIM, worker, 30) is None
            assert hashlib.sha256(external.read_bytes()).hexdigest() == digest
            # A second normal archive retains the original chain while granting neither generation execution.
            second_archive = tmp_path / "second-archive"
            project_archive.backup(second_archive)
            with disposable_database() as second_target:
                next_workspace = tmp_path / "restored-again"
                monkeypatch.setenv("RM_MIGRATION_DSN", second_target)
                project_archive.restore(second_archive, next_workspace)
                with (project_logins(second_target) as second,
                      psycopg.connect(second["RM_HUMAN_DSN"]) as human,
                      psycopg.connect(second["RM_SCHEDULER_DSN"]) as scheduler):
                    assert value(human, READ, finished) == {
                        **expected[str(finished)], "archived_workspace_id": str(origin),
                    }
                    second_work = value(human, READ, fresh["task_id"])
                    assert second_work["archived_workspace_id"] == str(paths.workspace_id(restored))
                    assert value(human, READ, foreign) is None
                    assert value(scheduler, CLAIM, worker, 30) is None


def test_archive_rejects_mismatched_source_workspace_and_does_not_publish_ancestry(tmp_path, monkeypatch):
    import psycopg

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    source = paths.initialize_workspace(tmp_path / "source")
    archive, restored = tmp_path / "archive", tmp_path / "restored"
    with disposable_database() as original, disposable_database() as destination:
        upgrade(original)
        with psycopg.connect(original, autocommit=True) as owner:
            database, = owner.execute("SELECT rm.current_database_id()").fetchone()
            owner.execute("SELECT rm.bind_research_workspace(%s,%s)", (paths.workspace_id(source), database))
        paths.bind_database(source, database)
        with paths.use_workspace(source, strict=True):
            monkeypatch.setenv("RM_MIGRATION_DSN", original)
            project_archive.backup(archive)
        manifest_path = archive / "manifest.json"
        marker = f"project/{paths.WORKSPACE_ID_FILE}"
        manifest = json.loads(manifest_path.read_bytes())
        selected = str(uuid4())
        (archive / marker).write_text(selected + "\n", encoding="ascii")
        monkeypatch.setenv("RM_MIGRATION_DSN", destination)
        with pytest.raises(ValueError, match="Invalid project archive entry"):
            project_archive.restore(archive, restored)
        # Even a matching file and manifest cannot attest to a different database binding.
        manifest["workspace_id"] = selected
        manifest["files"][marker] = project_archive._fingerprint(archive / marker)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with pytest.raises(ValueError, match="Restored workspace identity differs"):
            project_archive.restore(archive, restored)
        assert not restored.exists()
        with psycopg.connect(destination) as owner:
            assert owner.execute("SELECT count(*) FROM rm.restored_workspace_history").fetchone() == (0,)
            assert owner.execute("SELECT * FROM rm.current_workspace_binding()").fetchone() == (
                database, paths.workspace_id(source),
            )


@pytest.mark.parametrize("frozen_input", [False, True], ids=["legacy", "frozen-input"])
def test_restored_squad_approval_is_visible_without_wakeup_or_handoff(tmp_path, monkeypatch, frozen_input):
    import psycopg
    from psycopg.types.json import Jsonb

    from research_multiplier.protocol.serialization import fingerprint
    from research_multiplier.storage.artifacts import Artifacts
    from research_multiplier.storage.postgres import Store, bind_workspace
    from research_multiplier.workflows import workbench_agent_work as work, workbench_squad_runs as runs
    from tests.postgres.test_agent_work import value
    from tests.postgres.test_research_issues import DIRECTION, OFFER
    from tests.postgres.test_squad_run_transitions import APPROVE, BEGIN, DUE, READ_RUN, WAKE, authorization

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    source = paths.initialize_workspace(tmp_path / "source")
    origin = paths.workspace_id(source)
    archive, restored = tmp_path / "archive", tmp_path / "restored"
    with disposable_database() as original, disposable_database() as destination:
        upgrade(original, "0086")
        with project_logins(original) as logins, paths.use_workspace(source, strict=True):
            for key, setting in logins.items():
                monkeypatch.setenv(key, setting)
            bind_workspace(source)
            with (psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
                  psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler):
                identifier, plan, scopes = authorization(human, origin)
                if frozen_input:
                    original_text = "Approved synthetic material with CRLF.\r\n"
                    original_bytes = original_text.encode("utf-8")
                    digest = hashlib.sha256(original_bytes).hexdigest()
                    pin = {"reference_id": str(uuid4()), "sha256": digest}
                    pins = [{**pin, "source_id": str(origin)}]
                    offer_id = uuid4()
                    direction = {**DIRECTION, "required_capabilities": ["input-content.read"],
                                 "claim_id": None, "proof_note": None}
                    value(human, OFFER, origin, offer_id, Jsonb(direction), Jsonb(pins))
                    plan["offer"] = {"id": str(offer_id), "inputs": pins,
                                     "fingerprint": fingerprint({"direction": direction, "inputs": pins})}
                    source_files = [{**pin, "text": original_text}]
                    snapshot = Artifacts(paths.object_store()).put({
                        "format_version": 1, "run_id": str(identifier), "workspace_id": str(origin),
                        "user_id": str(value(human, "SELECT id FROM rm.current_local_user()")),
                        "offer_id": str(offer_id), "source_revision": str(uuid4()), "source_files": source_files,
                    })
                    metadata = {"format_version": 1, "sha256": snapshot["sha256"],
                                "file_count": 1, "byte_count": len(original_bytes)}
                    plan["source_snapshot"] = metadata
                    plan.pop("id")
                    plan["id"] = fingerprint(plan)
                    for role, scope in scopes.items():
                        scope["request_sha256"] = fingerprint({"run_id": str(identifier), "plan_id": plan["id"],
                                                               "role": role})
                value(human, APPROVE, identifier, Jsonb(plan), Jsonb(scopes))
                assert [r["id"] for r in value(scheduler, DUE)] == [str(identifier)]
                step = value(scheduler, BEGIN, identifier, "execute", uuid4(), "a" * 64, None)
                assert step["workspace_id"] == str(origin)
                archived_run = value(human, READ_RUN, identifier)
                assert archived_run["steps"][0]["task_id"] == step["id"]
            monkeypatch.setenv("RM_MIGRATION_DSN", original)
            project_archive.backup(archive)
            monkeypatch.setenv("RM_MIGRATION_DSN", destination)
            project_archive.restore(archive, restored)
        with (project_logins(destination) as logins, paths.use_workspace(restored, strict=True),
              psycopg.connect(logins["RM_HUMAN_DSN"], autocommit=True) as human,
              psycopg.connect(logins["RM_SCHEDULER_DSN"], autocommit=True) as scheduler):
            for key, setting in logins.items():
                monkeypatch.setenv(key, setting)
            historical = {**archived_run, "archived_workspace_id": str(origin)}
            assert historical["workspace_id"] == str(origin) != str(paths.workspace_id(restored))
            with Store() as store:
                if frozen_input:
                    assert runs.read_source_snapshot(store, identifier) == {
                        "source_snapshot": metadata, "source_files": source_files,
                    }
                    assert Artifacts(paths.object_store()).read(snapshot) == (
                        archive / "project" / "objects" / snapshot["sha256"]
                    ).read_bytes()
                    assert original_text.strip() not in json.dumps(historical)
                else:
                    with pytest.raises(work.AgentWorkError, match="agentWork.missing"):
                        runs.read_source_snapshot(store, identifier)
                with pytest.raises(work.AgentWorkError, match="agentWork.missing"):
                    runs.read_source_snapshot(store, uuid4())
            assert value(human, READ_RUN, identifier) == historical
            assert value(human, "SELECT rm.list_squad_runs(%s)", archived_run["offer_id"]) == [historical]
            assert value(human, "SELECT rm.list_squad_runs(%s)", uuid4()) == []
            assert value(human, "SELECT rm.squad_run_decisions(10)") == []
            assert value(scheduler, DUE) == [] and value(scheduler, WAKE) is None
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                value(scheduler, READ_RUN, identifier)
            with pytest.raises(psycopg.errors.NoDataFound):
                value(scheduler, BEGIN, identifier, "execute", uuid4(), "a" * 64, "b" * 64)
            with pytest.raises(psycopg.errors.NoDataFound):
                value(human, "SELECT rm.acknowledge_squad_uncertainty(%s,%s,%s)", identifier, step["id"],
                      "Historical approvals cannot be replaced here")
            assert value(human, READ_RUN, identifier) == historical
