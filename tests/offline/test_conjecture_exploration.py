# SPDX-License-Identifier: Apache-2.0
"""Offline unit tests for conjecture exploration, Formalpedia lead retrieval, and Lean screening (#79)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from research_multiplier.protocol import verification_plugins
from research_multiplier.workflows import conjecture_exploration as ce


pytestmark = pytest.mark.offline


def _write_formalpedia_snapshot(root: Path) -> Path:
    env_name = "a1b2c3d"
    env_rev = "a1b2c3d" + "0" * 33
    manifest = {
        "license": "Apache-2.0",
        "generated_at": "2026-11-01T00:00:00Z",
        "environments": [
            {
                "dir": env_name,
                "mathlib_rev": env_rev,
                "toolchain": "leanprover/lean4:v4.19.0",
            }
        ],
    }
    env_dir = root / "envs" / env_name
    env_dir.mkdir(parents=True, exist_ok=True)
    (root / "MANIFEST.json").write_text(json.dumps(manifest), encoding="utf-8")
    row = {
        "id": "fp-nat-add-zero",
        "env": env_name,
        "theorem_name": "Nat.add_zero_identity",
        "title": "Right identity of natural addition",
        "status": "Proved",
        "solutions": [
            {
                "status": "ACCEPTED",
                "proof_type": "prove",
                "sha256": "f" * 64,
            }
        ],
    }
    (env_dir / "index-00000.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    return root


def test_search_formalpedia_leads_reads_local_snapshot_offline_and_marks_leads(tmp_path):
    missing = ce.search_formalpedia_leads("addition", snapshot_path=None)
    assert missing["configured"] is False
    assert missing["matches"] == []

    snap = _write_formalpedia_snapshot(tmp_path / "fp-snap")
    result = ce.search_formalpedia_leads("natural addition", snapshot_path=snap)
    assert result["configured"] is True
    assert result["error"] is None
    assert len(result["matches"]) == 1
    hit = result["matches"][0]
    assert hit["kind"] == "formalpedia"
    assert hit["exact_key"] == "Nat.add_zero_identity"
    assert hit["replay_candidate"] is True
    assert hit["treat_as_lead"] is True

    bad = ce.search_formalpedia_leads("addition", snapshot_path=tmp_path / "does-not-exist")
    assert bad["configured"] is True
    assert bad["matches"] == []
    assert bad["error"] is not None


def test_validate_structured_proposal_rejects_unapproved_convenience_basis():
    allowed = {"00000000-0000-0000-0000-000000000001"}
    valid = {
        "statement": "Every natural number equals itself.",
        "formal": {"lean": {"proposition": "∀ n : Nat, n = n"}},
        "basis_version_ids": ["00000000-0000-0000-0000-000000000001"],
        "unknowns": ["Requires kernel check of reflexivity under approved basis."],
        "discriminating_check_idea": "Test small Nat values 0, 1, 2.",
    }
    clean = ce._validate_structured_proposal(valid, allowed, "lean-core")
    assert clean["statement"] == valid["statement"]

    # Extra unapproved convenience assumption UUID is rejected.
    with pytest.raises(ValueError, match="approved basis"):
        ce._validate_structured_proposal(
            {
                **valid,
                "basis_version_ids": [
                    "00000000-0000-0000-0000-000000000001",
                    "00000000-0000-0000-0000-000000000099",
                ],
            },
            allowed,
            "lean-core",
        )

    # Missing unknowns or discriminating_check_idea is rejected.
    with pytest.raises(ValueError, match="unknowns"):
        ce._validate_structured_proposal({**valid, "unknowns": []}, allowed, "lean-core")


def test_lean_plugin_screen_conjecture_catches_counterexample_and_syntax_errors():
    plugin = verification_plugins.get("lean-core")
    assert plugin.screen_conjecture is not None

    # False arithmetic conjecture caught immediately by low-cost finite screening.
    false_screen = plugin.screen_conjecture({"lean": {"proposition": "∀ n : Nat, n = 0"}}, [])
    assert false_screen["status"] == "counterexample_found"
    assert "witness" in false_screen

    # True arithmetic conjecture passes syntax and finite screening without false counterexample.
    true_screen = plugin.screen_conjecture({"lean": {"proposition": "∀ n : Nat, n + 0 = n"}}, [])
    assert true_screen["status"] == "no_counterexample_found"

    # Unsupported syntax is surfaced before proof effort starts.
    bad_syntax = plugin.screen_conjecture({"lean": {"proposition": "by sorry"}}, [])
    assert bad_syntax["status"] == "syntax_error"
