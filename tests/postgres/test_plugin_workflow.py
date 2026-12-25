# SPDX-License-Identifier: Apache-2.0
"""PostgreSQL 18 end-to-end tests for staged workflow/writing plugins (#463)."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys

import pytest

from research_multiplier.storage import paths
from research_multiplier.storage.migrate import migration_head, upgrade
from research_multiplier.storage.postgres import Store, bind_workspace
from research_multiplier.workflows import (
    customizations,
    intake,
    plugin_workflow as pw,
    workbench_sections,
)
from tests._native_db import disposable_database, disposable_project_logins


pytestmark = pytest.mark.postgres
ACTOR = "Plugin workflow researcher"
REASON = "Reviewed synthetic PaperShaper plugin deliverables and provenance."


_RUNNER_SCRIPT = """\
import hashlib
import json
import os
from pathlib import Path

# Isolation check: database credentials must never leak into plugin subprocesses.
leaked = [k for k in os.environ if k.startswith("RM_") and k.endswith("_DSN")]
if leaked:
    raise SystemExit(f"Unexpected database credentials in plugin environment: {leaked}")

req = json.loads(Path(os.environ["RM_PLUGIN_REQUEST"]).read_text(encoding="utf-8"))
workdir = Path(os.environ["RM_PLUGIN_WORKDIR"])
bundle = json.loads((workdir / req["workspace_bundle"]["bundle_path"]).read_text(encoding="utf-8"))
manifest = json.loads((Path(os.environ["RM_PLUGIN_DIR"]) / "rm-plugin.json").read_text(encoding="utf-8"))

claims = bundle.get("claims", [])
claim_id = claims[0]["id"] if claims else req["subject"]["claim_id"]
style = (req.get("customization") or {}).get("settings", {}).get("style", "default")

# PaperShaper-compatible evidence_map artifact + markdown outline.
ev_map = {
    "format_version": 1,
    "tool": manifest["name"],
    "tool_version": manifest["version"],
    "style": style,
    "input_bundle_sha256": req["workspace_bundle"]["bundle_sha256"],
    "entries": [
        {
            "claim_id": c["id"],
            "title": c["title"],
            "contract_sha256": c["contract_sha256"],
            "status": c["status"],
        }
        for c in claims
    ],
}
ev_map_bytes = json.dumps(ev_map, sort_keys=True, indent=2).encode("utf-8")
(workdir / "evidence_map.json").write_bytes(ev_map_bytes)
ev_map_sha = hashlib.sha256(ev_map_bytes).hexdigest()

outline_bytes = f"# Paper Outline ({style})\\n\\n- Primary claim: {claim_id}\\n".encode("utf-8")
(workdir / "outline.md").write_bytes(outline_bytes)
outline_sha = hashlib.sha256(outline_bytes).hexdigest()

response = {
    "protocol_version": 1,
    "request_id": req["request_id"],
    "status": "completed",
    "evidence_kind": "evidence_map",
    "used_basis": [item["id"] for item in req["inputs"]["basis"][:1]],
    "artifacts": [
        {
            "path": "evidence_map.json",
            "sha256": ev_map_sha,
            "media_type": "application/json",
            "role": "evidence_map",
        },
        {
            "path": "outline.md",
            "sha256": outline_sha,
            "media_type": "text/markdown",
            "role": "outline",
        },
    ],
    "deliverables": [
        {
            "kind": "evidence_map",
            "title": f"PaperShaper evidence map ({manifest['version']})",
            "artifact_path": "evidence_map.json",
            "summary": f"Mapped {len(claims)} workspace claims under style={style}.",
            "evidence_refs": [{"claim_id": c["id"], "sha256": c["contract_sha256"]} for c in claims],
            "metadata": {"style": style},
        },
        {
            "kind": "outline",
            "title": "Section outline draft",
            "artifact_path": "outline.md",
            "summary": "Reviewable section outline linked to workspace claims.",
            "evidence_refs": [{"claim_id": claim_id}],
        },
    ],
    "reverse_proposals": [
        {
            "title": "Verify boundary lemma cited in Section 3",
            "question": "Does the claimed inequality still hold at the n = 0 boundary case?",
            "deliverable": "Independently checked proof or counterexample receipt",
            "acceptance_criteria": "Independent checker records an exact receipt on the frozen scope.",
            "required_capabilities": ["research.draft"],
            "claim_id": claim_id,
            "rationale": "PaperShaper planning stage identified an unchecked edge case.",
        }
    ],
    "messages": [{"level": "info", "code": "papershaper.stage_completed", "text": "Stage finished cleanly."}],
    "plugin": {
        "name": manifest["name"],
        "version": manifest["version"],
        "source_sha256": "0" * 64,
    },
}
Path(os.environ["RM_PLUGIN_RESPONSE"]).write_text(json.dumps(response, indent=2), encoding="utf-8")
"""


def _create_plugin(
    root: Path,
    *,
    version: str = "1.0.0",
    network: bool = False,
    config_schema_version: int = 1,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "protocol_version": 1,
        "name": "org.example.papershaper",
        "version": version,
        "kind": "tool",
        "description": "Synthetic PaperShaper workflow plugin fixture.",
        "license": "Apache-2.0",
        "entry": {"command": [sys.executable, "runner.py"]},
        "environment": {"type": "system", "executables": ["python3"]},
        "capabilities": {
            "operations": ["run_stage"],
            "evidence_kinds": ["evidence_map", "outline"],
            "domains": ["paper-writing"],
            "workflow_stages": [
                {
                    "key": "evidence_map",
                    "title": "Build evidence map & outline",
                    "input_bundle_kinds": ["claims", "evidence", "literature", "decisions"],
                    "deliverable_kinds": ["evidence_map", "outline"],
                    "supports_reverse_proposals": True,
                    "config_schema_version": config_schema_version,
                }
            ],
            "ui_slot": {"surface": "workbench_panel", "label": "PaperShaper"},
        },
        "permissions": {"network": network, "external_models": False, "filesystem": "workdir"},
        "limits": {"timeout_ms": 30000, "memory_mb": 512},
    }
    (root / "rm-plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (root / "runner.py").write_text(_RUNNER_SCRIPT, encoding="utf-8")
    return root


def _freeze_claim(store: Store, *, title: str, sensitivity: str = "public") -> dict:
    body = json.dumps(
        {
            "title": title,
            "domain": "lean-core",
            "sensitivity": sensitivity,
            "statement": f"{title}: forall n : Nat, n = n",
            "formal": {"lean": {"proposition": "∀ n : Nat, n = n"}},
        }
    ).encode("utf-8")
    preview = intake.preview_target(store, body)
    frozen = intake.freeze_target(store, body, preview["target_sha256"], ACTOR, REASON)
    draft = intake.draft(store, b'{"items":[]}', target_id=frozen["id"])
    intake.confirm(store, draft["id"], draft["intake_sha256"], {}, ACTOR, REASON)
    return intake.target(store, frozen["id"])


def test_migration_0098_to_0099_and_end_to_end_subprocess_plugin_lifecycle(tmp_path, monkeypatch):
    import psycopg

    with disposable_database() as dsn:
        upgrade(dsn, "0098")
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT to_regclass('rm.plugin_workflow_runs')").fetchone() == (None,)
        upgrade(dsn)
        with psycopg.connect(dsn) as conn:
            assert conn.execute("SELECT version_num FROM public.rm_alembic_version").fetchone() == (migration_head(),)
            assert conn.execute("SELECT to_regclass('rm.plugin_workflow_runs') IS NOT NULL").fetchone() == (True,)
            assert conn.execute("SELECT to_regclass('rm.plugin_workflow_reviews') IS NOT NULL").fetchone() == (True,)

    plugin_dir = _create_plugin(tmp_path / "plugins" / "papershaper", version="1.0.0", config_schema_version=1)
    net_plugin_dir = _create_plugin(tmp_path / "plugins" / "net-papershaper", version="1.0.0", network=True)

    with disposable_project_logins() as logins:
        for name in tuple(os.environ):
            if name.startswith(("RM_", "RESEARCH_MULTIPLIER_")):
                monkeypatch.delenv(name)
        for name, value in logins.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
        monkeypatch.setenv("RM_USER_CUSTOMIZATIONS_DIR", str(tmp_path / "user-cust"))
        workspace = paths.initialize_workspace(tmp_path / "project")
        with paths.use_workspace(workspace, strict=True):
            bind_workspace(workspace)

            # Attach a #464 plugin_config customization for PaperShaper.
            cfg = customizations.save_customization(
                "plugin_config",
                "papershaper-nature",
                {
                    "format_version": 1,
                    "kind": "plugin_config",
                    "id": "papershaper-nature",
                    "schema_version": 1,
                    "plugin_name": "org.example.papershaper",
                    "settings": {"style": "nature-concise"},
                    "sensitivity": "public",
                },
                scope="project",
                workspace=workspace,
            )

            with Store() as store:
                pub_claim = _freeze_claim(store, title="Public paper claim", sensitivity="public")
                priv_claim = _freeze_claim(store, title="Private draft claim", sensitivity="restricted")

                # 1. D4 enforcement: networked plugin refuses restricted claim bundle even if allow_network=True.
                with pytest.raises(pw.PluginWorkflowError, match="Restricted workspace records"):
                    pw.run_stage(
                        store,
                        net_plugin_dir,
                        stage="evidence_map",
                        actor=ACTOR,
                        claim_ids=[priv_claim["claim_id"]],
                        workspace=workspace,
                        allow_network=True,
                    )

                # 2. Execute isolated subprocess plugin on public claim with pinned #464 config.
                run_1 = pw.run_stage(
                    store,
                    plugin_dir,
                    stage="evidence_map",
                    actor=ACTOR,
                    claim_ids=[pub_claim["claim_id"]],
                    config_id="papershaper-nature",
                    workspace=workspace,
                )
                assert run_1["status"] == "completed"
                assert run_1["review_status"] == "pending_review"
                assert run_1["customization_sha256"] == cfg["content_sha256"]
                assert len(run_1["deliverables"]) == 2
                assert len(run_1["reverse_proposals"]) == 1

                # Verify #464 B7 customization pin was recorded for this plugin run.
                pins = customizations.list_pins(store, "plugin_run", run_1["id"])
                assert len(pins) == 1
                assert pins[0]["content_sha256"] == cfg["content_sha256"]

                # Deliverable appears in the unified Review Inbox without mutating the claim!
                inbox = workbench_sections.inbox(store)
                plugin_inbox = [item for item in inbox["items"] if item["kind"] == "review_plugin_deliverable"]
                assert len(plugin_inbox) == 1
                assert str(plugin_inbox[0]["item_id"]) == run_1["id"]
                [claim_after] = store.query(
                    "human", "SELECT status FROM rm.claims WHERE id = %s", pub_claim["claim_id"]
                )
                assert claim_after["status"] == "open"

                # 3. Return deliverable for revision, verify inbox clears and status updates.
                returned = pw.review_run(
                    store,
                    run_1["id"],
                    decision="return",
                    actor=ACTOR,
                    reason="Tighten Section 3 evidence mapping before approval.",
                )
                assert returned["review_status"] == "returned"
                assert not [
                    item
                    for item in workbench_sections.inbox(store)["items"]
                    if item["kind"] == "review_plugin_deliverable"
                ]

                # 4. Upgrade plugin to 2.0.0 with config_schema_version=2 -> records new source_sha256 & warning!
                _create_plugin(plugin_dir, version="2.0.0", config_schema_version=2)
                run_2 = pw.run_stage(
                    store,
                    plugin_dir,
                    stage="evidence_map",
                    actor=ACTOR,
                    claim_ids=[pub_claim["claim_id"]],
                    config_id="papershaper-nature",
                    workspace=workspace,
                )
                assert run_2["plugin_version"] == "2.0.0"
                assert run_2["plugin_source_sha256"] != run_1["plugin_source_sha256"]
                assert run_2["plugin_record"]["warnings"][0]["code"] == "plugin.config_schema_mismatch"

                # 5. Uninstall plugin from disk -> recorded runs remain safely readable and reviewable!
                shutil.rmtree(plugin_dir)
                assert not plugin_dir.exists()

                approved = pw.review_run(
                    store,
                    run_2["id"],
                    decision="approve",
                    actor=ACTOR,
                    reason="Evidence map verified; accept reverse Research Issue proposal.",
                    accept_reverse_proposals=True,
                )
                assert approved["review_status"] == "approved"
                assert len(approved["offered_issue_ids"]) == 1

                # Confirm reverse proposal created a real Research Issue offer in this workspace.
                offers = store.query("human", "SELECT * FROM rm.read_research_offers(%s, NULL)", store.workspace_id)
                assert any(str(row["id"]) == approved["offered_issue_ids"][0] for row in offers)
                assert len(pw.list_runs(store)) == 2
