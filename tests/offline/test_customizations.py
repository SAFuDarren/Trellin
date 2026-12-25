# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for managed user and project customization files (#464)."""

from __future__ import annotations

import json

import pytest

from research_multiplier.cli import main
from research_multiplier.storage import paths
from research_multiplier.workflows import customizations as cust


pytestmark = pytest.mark.offline


def test_precedence_builtin_user_project_and_duplicate_toggle(tmp_path):
    user_dir = tmp_path / "user-cust"
    ws = paths.initialize_workspace(tmp_path / "project-a")

    # 1. Built-in default is active initially.
    base = cust.inspect_customization("workflow_template", "proof-execution-review", workspace=ws, user_dir=user_dir)
    assert base["scope"] == "builtin"

    # 2. User override takes precedence over built-in.
    user_doc = {**base["document"], "summary": "User customized proof workflow.", "sensitivity": "restricted"}
    saved_user = cust.save_customization(
        "workflow_template", "proof-execution-review", user_doc, scope="user", workspace=ws, user_dir=user_dir
    )
    assert saved_user["scope"] == "user"
    resolved = cust.inspect_customization(
        "workflow_template", "proof-execution-review", workspace=ws, user_dir=user_dir
    )
    assert resolved["scope"] == "user"
    assert resolved["document"]["summary"] == "User customized proof workflow."

    # 3. Project override takes precedence over user and built-in.
    proj_doc = {**base["document"], "summary": "Project specific proof workflow.", "sensitivity": "public"}
    cust.save_customization(
        "workflow_template", "proof-execution-review", proj_doc, scope="project", workspace=ws, user_dir=user_dir
    )
    resolved_proj = cust.inspect_customization(
        "workflow_template", "proof-execution-review", workspace=ws, user_dir=user_dir
    )
    assert resolved_proj["scope"] == "project"
    assert resolved_proj["document"]["summary"] == "Project specific proof workflow."

    # 4. Disabling project override falls back cleanly to user override without deleting files.
    cust.set_enabled(
        "workflow_template", "proof-execution-review", False, scope="project", workspace=ws, user_dir=user_dir
    )
    fallback = cust.inspect_customization(
        "workflow_template", "proof-execution-review", workspace=ws, user_dir=user_dir
    )
    assert fallback["scope"] == "user"
    assert (ws / "customizations" / "workflow_templates" / "proof-execution-review.json").is_file()

    # 5. Duplicating a built-in creates a distinct customizable file referencing source_builtin_id.
    dup = cust.duplicate_builtin(
        "skill", "counterexample-first", "my-counterexample", scope="project", workspace=ws, user_dir=user_dir
    )
    assert dup["scope"] == "project"
    assert dup["document"]["source_builtin_id"] == "counterexample-first"


def test_malformed_overrides_fail_safely_and_upgrade_warnings_preserve_files(tmp_path):
    user_dir = tmp_path / "user-cust"
    ws = paths.initialize_workspace(tmp_path / "project-a")

    # Write a malformed JSON file and a schema-invalid file directly into project customizations.
    bad_dir = ws / "customizations" / "prompts"
    bad_dir.mkdir(parents=True, exist_ok=True)
    (bad_dir / "broken-json.json").write_text("{not valid json", encoding="utf-8")
    (bad_dir / "bad-schema.json").write_text(
        json.dumps({"format_version": 1, "kind": "prompt", "id": "wrong-id", "schema_version": 1}),
        encoding="utf-8",
    )

    # Save a valid plugin config at schema_version=1.
    cfg_doc = {
        "format_version": 1,
        "kind": "plugin_config",
        "id": "writer-default",
        "schema_version": 1,
        "plugin_name": "org.example.writer",
        "settings": {"style": "concise"},
        "sensitivity": "public",
    }
    saved_cfg = cust.save_customization("plugin_config", "writer-default", cfg_doc, scope="user", user_dir=user_dir)
    orig_bytes = (user_dir / "plugin_configs" / "writer-default.json").read_bytes()

    # Listing succeeds, built-in workflows stay intact, and malformed files surface actionable diagnostics.
    listing = cust.list_customizations(
        workspace=ws,
        user_dir=user_dir,
        plugin_schema_versions={"org.example.writer": 2},
    )
    assert len(listing["diagnostics"]) == 2
    effective_ids = {(item["kind"], item["id"]) for item in listing["effective"]}
    assert ("workflow_template", "proof-execution-review") in effective_ids
    assert ("plugin_config", "writer-default") in effective_ids
    # Upgraded plugin schema mismatch warns without modifying the user's file.
    assert len(listing["warnings"]) == 1
    assert listing["warnings"][0]["installed_schema_version"] == 2
    assert (user_dir / "plugin_configs" / "writer-default.json").read_bytes() == orig_bytes
    assert saved_cfg["content_sha256"]


def test_d4_export_import_workspace_isolation_and_cli(tmp_path, monkeypatch, capsys):
    user_dir = tmp_path / "user-cust"
    ws_a = paths.initialize_workspace(tmp_path / "ws-a")
    ws_b = paths.initialize_workspace(tmp_path / "ws-b")
    monkeypatch.setenv("RM_USER_CUSTOMIZATIONS_DIR", str(user_dir))

    cust.save_customization(
        "prompt",
        "public-prompt",
        {
            "format_version": 1,
            "kind": "prompt",
            "id": "public-prompt",
            "schema_version": 1,
            "name": "Public reviewer prompt",
            "role": "reviewer",
            "template": "Review {{claim_id}}.",
            "variables": ["claim_id"],
            "sensitivity": "public",
        },
        scope="project",
        workspace=ws_a,
    )
    cust.save_customization(
        "prompt",
        "private-prompt",
        {
            "format_version": 1,
            "kind": "prompt",
            "id": "private-prompt",
            "schema_version": 1,
            "name": "Private local prompt",
            "role": "executor",
            "template": "Private instructions for {{claim_id}}.",
            "variables": ["claim_id"],
            "sensitivity": "restricted",
        },
        scope="project",
        workspace=ws_a,
    )

    # Workspace B does not see Workspace A's project customizations.
    ws_b_ids = {(item["kind"], item["id"]) for item in cust.list_customizations(workspace=ws_b)["effective"]}
    assert ("prompt", "public-prompt") not in ws_b_ids
    assert ("prompt", "private-prompt") not in ws_b_ids

    # Default export omits restricted customizations (D4).
    pack_path = tmp_path / "pack-public.json"
    exported = cust.export_pack(pack_path, scope="project", workspace=ws_a)
    assert exported["exported_count"] == 1
    assert exported["skipped_restricted"] == ["prompt/private-prompt"]

    imported = cust.import_pack(pack_path, scope="project", workspace=ws_b)
    assert imported["imported_count"] == 1
    assert cust.inspect_customization("prompt", "public-prompt", workspace=ws_b)["scope"] == "project"

    # CLI smoke test.
    assert main(["--workspace", str(ws_b), "customize", "validate"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["valid"] is True
    assert main(["--workspace", str(ws_b), "customize", "inspect", "prompt", "public-prompt"]) == 0
    inspected = json.loads(capsys.readouterr().out)
    assert inspected["id"] == "public-prompt"
