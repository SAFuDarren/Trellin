# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL 18 tests for B7 customization pinning and backup/restore round-trip (#464)."""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from research_multiplier.storage import paths, project_archive
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import customizations as cust
from tests._native_db import disposable_database, disposable_project_logins, project_logins


pytestmark = pytest.mark.postgres
ACTOR = "Customization researcher"


def test_migration_0097_to_0098_pinning_history_and_backup_restore_roundtrip(tmp_path, monkeypatch):
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0097")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.customization_pins')").fetchone() == (None,)
        upgrade(dsn)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (migration_head(),)
            assert conn.execute("SELECT to_regclass('rm.customization_pins') IS NOT NULL").fetchone() == (True,)

    user_dir = tmp_path / "user-customizations"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("RM_USER_CUSTOMIZATIONS_DIR", str(user_dir))

    with disposable_database() as source_dsn, disposable_database() as target_dsn:
        upgrade(source_dsn)
        source_ws = paths.initialize_workspace(tmp_path / "source-project")
        with project_logins(source_dsn) as logins:
            for name in tuple(os.environ):
                if name.startswith("RM_") and name != "RM_USER_CUSTOMIZATIONS_DIR":
                    monkeypatch.delenv(name)
            for name, value in logins.items():
                monkeypatch.setenv(name, value)
            monkeypatch.setenv("RM_MIGRATION_DSN", source_dsn)

            with paths.use_workspace(source_ws, strict=True):
                bind_workspace(source_ws)

                # Save a private user customization (outside workspace) and a project customization (inside workspace).
                cust.save_customization(
                    "prompt",
                    "device-only-prompt",
                    {
                        "format_version": 1,
                        "kind": "prompt",
                        "id": "device-only-prompt",
                        "schema_version": 1,
                        "name": "Device local private prompt",
                        "role": "reviewer",
                        "template": "Private device guidance.",
                        "sensitivity": "restricted",
                    },
                    scope="user",
                    user_dir=user_dir,
                )
                v1 = cust.save_customization(
                    "workflow_template",
                    "custom-research-flow",
                    {
                        "format_version": 1,
                        "kind": "workflow_template",
                        "id": "custom-research-flow",
                        "schema_version": 1,
                        "name": "Custom flow v1",
                        "summary": "Version 1 template.",
                        "stages": [{"key": "plan", "role": "proposer"}],
                        "sensitivity": "public",
                    },
                    scope="project",
                    workspace=source_ws,
                    user_dir=user_dir,
                )

                run_1 = uuid4()
                run_2 = uuid4()
                with Store() as store:
                    pin_1 = cust.pin_for_run(
                        store,
                        "squad_run",
                        run_1,
                        kind="workflow_template",
                        customization_id="custom-research-flow",
                        actor=ACTOR,
                        workspace=source_ws,
                        user_dir=user_dir,
                    )
                    assert pin_1["content_sha256"] == v1["content_sha256"]

                    # Edit the customization file on disk; historical pin_1 stays immutable while run_2 gets v2.
                    v2 = cust.save_customization(
                        "workflow_template",
                        "custom-research-flow",
                        {
                            **v1["document"],
                            "name": "Custom flow v2",
                            "summary": "Updated version 2 template.",
                        },
                        scope="project",
                        workspace=source_ws,
                        user_dir=user_dir,
                    )
                    assert v2["content_sha256"] != v1["content_sha256"]

                    pin_2 = cust.pin_for_run(
                        store,
                        "squad_run",
                        run_2,
                        kind="workflow_template",
                        customization_id="custom-research-flow",
                        actor=ACTOR,
                        workspace=source_ws,
                        user_dir=user_dir,
                    )
                    assert pin_2["content_sha256"] == v2["content_sha256"]

                    [historical] = cust.list_pins(store, "squad_run", run_1)
                    assert historical["content_sha256"] == v1["content_sha256"]
                    assert historical["snapshot"]["document"]["name"] == "Custom flow v1"

                # Backup workspace -> includes project/customizations/* and excludes device-local user_dir!
                archive_dir = tmp_path / "backup-archive"
                project_archive.backup(archive_dir)
                assert (
                    archive_dir / "project" / "customizations" / "workflow_templates" / "custom-research-flow.json"
                ).is_file()
                assert not any(archive_dir.rglob("*device-only-prompt*"))

        # Restore into a fresh workspace and fresh disposable database with a clean user customization dir.
        restored_ws = tmp_path / "restored-project"
        empty_user_dir = tmp_path / "clean-user-dir"
        monkeypatch.setenv("RM_MIGRATION_DSN", target_dsn)
        project_archive.restore(archive_dir, restored_ws)

        restored_item = cust.inspect_customization(
            "workflow_template", "custom-research-flow", workspace=restored_ws, user_dir=empty_user_dir
        )
        assert restored_item["scope"] == "project"
        assert restored_item["content_sha256"] == v2["content_sha256"]
        assert restored_item["document"]["name"] == "Custom flow v2"

        with project_logins(target_dsn) as restored_logins:
            for name, value in restored_logins.items():
                monkeypatch.setenv(name, value)
            with paths.use_workspace(restored_ws, strict=True), Store() as store:
                [restored_pin_1] = cust.list_pins(store, "squad_run", run_1)
                [restored_pin_2] = cust.list_pins(store, "squad_run", run_2)
                assert restored_pin_1["content_sha256"] == v1["content_sha256"]
                assert restored_pin_2["content_sha256"] == v2["content_sha256"]


def test_customization_pins_append_only_and_role_guards(tmp_path, monkeypatch):
    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith("RM_"):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        ws = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(ws, strict=True):
            bind_workspace(ws)
            with Store() as store:
                pin = cust.pin_for_run(
                    store,
                    "delivery",
                    uuid4(),
                    kind="workflow_template",
                    customization_id="proof-execution-review",
                    actor=ACTOR,
                    workspace=ws,
                )
                assert pin["scope"] == "builtin"
                # Agent role cannot directly insert/pin or mutate customization_pins.
                with pytest.raises(Exception):
                    store.query("agent", "SELECT rm.list_customization_pins('delivery', %s)", uuid4())
                with pytest.raises(Exception):
                    store.query("human", "DELETE FROM rm.customization_pins")
