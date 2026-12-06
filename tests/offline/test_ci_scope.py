# SPDX-License-Identifier: Apache-2.0
"""Offline tests for CI regression scope classification and deterministic pytest sharding."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import re
import sys

import pytest


pytestmark = pytest.mark.offline
ROOT = Path(__file__).resolve().parents[2]


def _load_scope_module():
    name = "ci_scope"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "ci_scope.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_non_pr_events_always_run_full_postgres_and_lean(event):
    mod = _load_scope_module()
    decision = mod.classify_scope(event, ["README.md"])
    assert decision.full is True
    assert decision.lean is True


def test_pr_with_empty_diff_fails_closed():
    mod = _load_scope_module()
    decision = mod.classify_scope("pull_request", [])
    assert decision.full is True
    assert decision.lean is True


def test_pr_confined_to_docs_web_and_version_bump_skips_heavy_lanes():
    mod = _load_scope_module()
    decision = mod.classify_scope(
        "pull_request",
        [
            "web/src/App.tsx",
            "research_multiplier/workbench/app/index.html",
            "docs/engineering.md",
            "CHANGELOG.md",
            "changes/333.md",
            "tests/compat_validation/PACKAGE_VERSION",
            "pyproject.toml",
        ],
        version_only_pyproject=True,
    )
    assert decision.full is False
    assert decision.lean is False


def test_pr_with_non_version_pyproject_edit_runs_full_and_lean():
    mod = _load_scope_module()
    decision = mod.classify_scope("pull_request", ["pyproject.toml"], version_only_pyproject=False)
    assert decision.full is True
    assert decision.lean is True


@pytest.mark.parametrize(
    "paths",
    [
        ["scripts/audit_dependencies.py", "tests/offline/test_dependency_audit.py"],
        [".github/workflows/tests.yml"],
        ["tests/postgres/test_workbench_routes.py"],
        ["tests/fixtures/workbench_fixture.py", "CHANGELOG.md"],
        ["research_multiplier/workflows/workbench_project_canvas.py", "research_multiplier/cli/research_cli.py"],
        ["research_multiplier/workflows/source_writeback.py", "research_multiplier/workbench/desktop.py"],
        ["research_multiplier/workflows/workbench_conversations.py", "research_multiplier/workflows/workbench_squads.py"],
    ],
)
def test_pr_in_lean_safe_paths_runs_postgres_and_skips_lean(paths):
    mod = _load_scope_module()
    decision = mod.classify_scope("pull_request", paths)
    assert decision.full is True
    assert decision.lean is False


@pytest.mark.parametrize(
    "path",
    [
        "research_multiplier/workbench/server.py",
        "research_multiplier/models/connections.py",
        "research_multiplier/proof/lean_reductions.py",
        "research_multiplier/storage/migrate.py",
        "research_multiplier/cli/lean_cli.py",
        "research_multiplier/cli/advance_cli.py",
        "research_multiplier/workflows/lean_workflow.py",
        "research_multiplier/workflows/workbench_activity.py",
        "research_multiplier/workflows/workbench_guidance.py",
        "research_multiplier/workflows/workbench_research_issues.py",
        "lean/lake-manifest.json",
        "tests/lean/test_source_scope.py",
        "tests/postgres/test_claim_assurance.py",
        "tests/postgres/test_library_revisions.py",
        ".github/workflows/checks.yml",
        ".github/actions/setup-lean/action.yml",
        "scripts/ci_scope.py",
        "tests/compat_validation/run_regressions.py",
    ],
)
def test_pr_touching_package_lean_or_checks_runs_full_and_lean(path):
    mod = _load_scope_module()
    decision = mod.classify_scope("pull_request", [path])
    assert decision.full is True
    assert decision.lean is True


def test_lean_safe_package_modules_do_not_import_lean_or_proof_paths():
    """Fail closed if a module matched by LEAN_SAFE_PATTERNS starts importing Lean or proof code."""
    mod = _load_scope_module()
    forbidden_import = re.compile(r"^\s*(?:from|import)\b.*(?:lean|proof_draft|proof_task|lemma_plan|premises)")
    checked = 0
    for path in sorted((ROOT / "research_multiplier").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        decision = mod.classify_scope("pull_request", [rel])
        if decision.lean:
            continue
        checked += 1
        offenders = [
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if forbidden_import.search(line)
        ]
        assert not offenders, f"{rel} skips Lean on PRs but imports Lean/proof modules: {offenders}"
    assert checked > 0, "Expected at least one Lean-safe package module to be audited."


def test_every_repo_file_with_lean_marker_triggers_lean_regressions():
    """Fail closed if a new pytest.mark.lean test is added under tests/postgres or elsewhere."""
    mod = _load_scope_module()
    marker_re = re.compile(r"pytest\.mark\.lean\b")
    lean_files = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        rel = path.relative_to(ROOT).as_posix()
        if rel == "tests/offline/test_ci_scope.py":
            continue
        if marker_re.search(path.read_text(encoding="utf-8")):
            lean_files.append(rel)
    assert lean_files, "Expected at least one pytest.mark.lean test file in tests/."
    for rel in lean_files:
        decision = mod.classify_scope("pull_request", [rel])
        assert decision.full is True and decision.lean is True, f"{rel} contains pytest.mark.lean but skipped Lean!"


@pytest.mark.parametrize(
    ("full", "lean", "pg_result", "lean_result", "accept"),
    [
        ("false", "false", "skipped", "skipped", True),
        ("true", "false", "success", "skipped", True),
        ("true", "true", "success", "success", True),
        ("false", "false", "success", "success", True),
        (None, "false", "skipped", "skipped", False),
        ("false", None, "skipped", "skipped", False),
        ("", "false", "skipped", "skipped", False),
        ("false", "", "skipped", "skipped", False),
        ("False", "false", "skipped", "skipped", False),
        ("false", "0", "skipped", "skipped", False),
        ("false", "true", "skipped", "success", False),
        ("false", "true", "skipped", "skipped", False),
        ("true", "false", "success", "failure", False),
    ],
)
def test_gate_classifications(monkeypatch, full, lean, pg_result, lean_result, accept):
    monkeypatch.setenv("SCOPE_RESULT", "success")
    for key, flag in (("FULL_REQUIRED", full), ("LEAN_REQUIRED", lean)):
        if flag is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, flag)
    for lane in ("PG_INREPO_RESULT", "PG_COMPAT_RESULT"):
        monkeypatch.setenv(lane, pg_result)
    for lane in ("LEAN_INREPO_RESULT", "LEAN_COMPAT_RESULT"):
        monkeypatch.setenv(lane, lean_result)
    gate = _load_scope_module().main
    if accept:
        assert gate(["gate"]) == 0
    else:
        with pytest.raises(SystemExit):
            gate(["gate"])


@pytest.mark.parametrize("bad_result", ["failure", "cancelled", "skipped", ""])
@pytest.mark.parametrize("lane", ["PG_INREPO_RESULT", "PG_COMPAT_RESULT", "LEAN_INREPO_RESULT", "LEAN_COMPAT_RESULT"])
def test_gate_requires_each_selected_lane_to_succeed(monkeypatch, lane, bad_result):
    monkeypatch.setenv("SCOPE_RESULT", "success")
    monkeypatch.setenv("FULL_REQUIRED", "true")
    monkeypatch.setenv("LEAN_REQUIRED", "true")
    for key in ("PG_INREPO_RESULT", "PG_COMPAT_RESULT", "LEAN_INREPO_RESULT", "LEAN_COMPAT_RESULT"):
        monkeypatch.setenv(key, "success")
    monkeypatch.setenv(lane, bad_result)
    with pytest.raises(SystemExit, match="Required release regressions failed"):
        _load_scope_module().main(["gate"])


def test_gate_rejects_failed_classifier_even_when_all_lanes_skip(monkeypatch):
    monkeypatch.setenv("SCOPE_RESULT", "failure")
    monkeypatch.setenv("FULL_REQUIRED", "false")
    monkeypatch.setenv("LEAN_REQUIRED", "false")
    for key in ("PG_INREPO_RESULT", "PG_COMPAT_RESULT", "LEAN_INREPO_RESULT", "LEAN_COMPAT_RESULT"):
        monkeypatch.setenv(key, "skipped")
    with pytest.raises(SystemExit, match="classification did not succeed"):
        _load_scope_module().main(["gate"])


def test_shard_plugin_partitions_items_without_overlap_or_loss():
    mod = _load_scope_module()

    class _FakeHook:
        def __init__(self):
            self.deselected = []

        def pytest_deselected(self, items):
            self.deselected.extend(items)

    class _FakeConfig:
        def __init__(self):
            self.hook = _FakeHook()

    all_items = [f"test_{i}" for i in range(11)]
    seen = []
    for shard in range(2):
        items = list(all_items)
        cfg = _FakeConfig()
        mod._ShardPlugin(shard, 2).pytest_collection_modifyitems(cfg, items)
        assert len(items) + len(cfg.hook.deselected) == len(all_items)
        seen.extend(items)
    assert sorted(seen) == sorted(all_items)
    assert len(seen) == len(all_items)
