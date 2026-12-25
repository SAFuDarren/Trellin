# SPDX-License-Identifier: Apache-2.0
"""Offline unit and schema tests for staged workflow/writing plugins (#463)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys

import pytest

from research_multiplier.workflows import plugin_workflow as pw


pytestmark = pytest.mark.offline

DIGEST = "a" * 64
UUID_1 = "0b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f60"
UUID_2 = "1b6b2f6e-8d1a-4c2b-9f57-3a1c2d4e5f61"


def _write_synthetic_plugin(
    root: Path,
    *,
    name: str = "org.example.papershaper",
    version: str = "1.0.0",
    network: bool = False,
    external_models: bool = False,
    config_schema_version: int = 1,
) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    manifest = {
        "protocol_version": 1,
        "name": name,
        "version": version,
        "kind": "tool",
        "description": "Synthetic PaperShaper-compatible writing and planning workflow plugin.",
        "license": "Apache-2.0",
        "entry": {"command": [sys.executable, "runner.py"]},
        "environment": {"type": "system", "executables": ["python3"]},
        "capabilities": {
            "operations": ["run_stage"],
            "evidence_kinds": ["evidence_map", "section_draft", "rebuttal_audit"],
            "domains": ["paper-writing"],
            "workflow_stages": [
                {
                    "key": "evidence_map",
                    "title": "Build evidence map & paper plan",
                    "input_bundle_kinds": ["claims", "evidence", "literature", "decisions"],
                    "deliverable_kinds": ["evidence_map", "outline"],
                    "supports_reverse_proposals": True,
                    "config_schema_version": config_schema_version,
                }
            ],
            "ui_slot": {"surface": "workbench_panel", "label": "PaperShaper"},
        },
        "permissions": {"network": network, "external_models": external_models, "filesystem": "workdir"},
        "limits": {"timeout_ms": 30000, "memory_mb": 512},
    }
    (root / "rm-plugin.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (root / "runner.py").write_text("print('stub')\n", encoding="utf-8")
    return root


def test_discover_plugins_manifest_validation_and_ui_slots(tmp_path):
    plugins_dir = tmp_path / "plugins"
    valid_dir = _write_synthetic_plugin(plugins_dir / "papershaper")
    broken_dir = plugins_dir / "broken-plugin"
    broken_dir.mkdir(parents=True)
    (broken_dir / "rm-plugin.json").write_text("{invalid json", encoding="utf-8")

    discovered = pw.discover_plugins(plugins_dir)
    assert len(discovered["plugins"]) == 1
    assert discovered["plugins"][0]["name"] == "org.example.papershaper"
    assert len(discovered["slots"]) == 1
    assert discovered["slots"][0]["surface"] == "workbench_panel"
    assert discovered["slots"][0]["label"] == "PaperShaper"
    assert len(discovered["diagnostics"]) == 1
    assert pw.load_plugin_manifest(valid_dir)["source_sha256"]


def test_plugin_list_cli_outputs_discovered_slots(tmp_path, capsys):
    from research_multiplier.cli import main as cli_main

    plugins_dir = tmp_path / "plugins"
    _write_synthetic_plugin(plugins_dir / "papershaper")
    assert cli_main(["plugin", "list", "--dir", str(plugins_dir)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["plugins"][0]["name"] == "org.example.papershaper"
    assert payload["slots"][0]["label"] == "PaperShaper"


def test_d4_permission_enforcement_blocks_unauthorized_and_restricted_sends(tmp_path):
    loaded_net = pw.load_plugin_manifest(_write_synthetic_plugin(tmp_path / "net-plugin", network=True))
    manifest_net = loaded_net["manifest"]

    # Network denied by default.
    with pytest.raises(pw.PluginWorkflowError, match="network access"):
        pw.enforce_plugin_permissions(manifest_net, sensitivity="public", allow_network=False)

    # Allowed for public bundle when explicitly authorized.
    eff = pw.enforce_plugin_permissions(manifest_net, sensitivity="public", allow_network=True)
    assert eff["network"] is True

    # Restricted bundle blocked even when allow_network=True!
    with pytest.raises(pw.PluginWorkflowError, match="Restricted workspace records"):
        pw.enforce_plugin_permissions(manifest_net, sensitivity="restricted", allow_network=True)

    # Customization override can restrict network=False so restricted bundle is allowed offline.
    restricted_eff = pw.enforce_plugin_permissions(
        manifest_net,
        sensitivity="restricted",
        allow_network=False,
        config_permissions_override={"network": False},
    )
    assert restricted_eff["network"] is False

    # Customization override cannot escalate a manifest that declares network=False.
    loaded_local = pw.load_plugin_manifest(_write_synthetic_plugin(tmp_path / "local-plugin", network=False))
    with pytest.raises(pw.PluginWorkflowError, match="cannot grant network"):
        pw.enforce_plugin_permissions(
            loaded_local["manifest"],
            sensitivity="public",
            allow_network=True,
            config_permissions_override={"network": True},
        )


def test_response_verification_recomputes_hashes_and_enforces_basis_subset(tmp_path):
    loaded = pw.load_plugin_manifest(_write_synthetic_plugin(tmp_path / "plugin"))
    manifest = loaded["manifest"]
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    ev_map_bytes = b'{"format_version":1,"sections":[]}\n'
    (workdir / "evidence_map.json").write_bytes(ev_map_bytes)
    actual_sha = hashlib.sha256(ev_map_bytes).hexdigest()

    good_response = {
        "protocol_version": 1,
        "request_id": UUID_1,
        "status": "completed",
        "evidence_kind": "evidence_map",
        "used_basis": [UUID_2],
        "artifacts": [
            {
                "path": "evidence_map.json",
                "sha256": actual_sha,
                "media_type": "application/json",
                "role": "deliverable",
            }
        ],
        "deliverables": [
            {
                "kind": "evidence_map",
                "title": "Section evidence map",
                "artifact_path": "evidence_map.json",
                "summary": "Maps verified claims to paper sections.",
                "evidence_refs": [{"claim_id": UUID_1, "sha256": DIGEST}],
            }
        ],
        "reverse_proposals": [
            {
                "title": "Verify missing boundary lemma",
                "question": "Check the edge case n = 0.",
                "deliverable": "Checked proof receipt",
                "acceptance_criteria": "Independent verifier accepts the proof.",
                "required_capabilities": ["research.draft"],
                "claim_id": UUID_1,
                "rationale": "Needed by Section 3 proof sketch.",
            }
        ],
        "plugin": {"name": manifest["name"], "version": manifest["version"], "source_sha256": loaded["source_sha256"]},
    }
    verified = pw._validate_and_verify_response(
        good_response,
        request_id=UUID_1,
        manifest=manifest,
        allowed_basis_ids={UUID_2},
        workdir=workdir,
    )
    assert verified["deliverables"][0]["artifact_sha256"] == actual_sha
    assert len(verified["reverse_proposals"]) == 1

    # Tampered artifact SHA-256 is rejected.
    tampered = {
        **good_response,
        "artifacts": [{**good_response["artifacts"][0], "sha256": "0" * 64}],
    }
    with pytest.raises(pw.PluginWorkflowError, match="digest mismatch"):
        pw._validate_and_verify_response(
            tampered, request_id=UUID_1, manifest=manifest, allowed_basis_ids={UUID_2}, workdir=workdir
        )

    # Unsupplied basis ID is rejected.
    with pytest.raises(pw.PluginWorkflowError, match="not supplied"):
        pw._validate_and_verify_response(
            good_response, request_id=UUID_1, manifest=manifest, allowed_basis_ids=set(), workdir=workdir
        )
